"""Start PCs from the person's own OneDrive or Google Drive, with no Boot-Anything server at home.

The website signs in to one of the two with the device code sign-in of RFC 8628, and fills a folder
there: OneDrive's app folder (Apps/Boot-Anything) or the folder Boot-Anything in My Drive. On the
PC, linux/rootfs/bin/boot-anything-cloud signs in the same way, reads the manifest, downloads the
chosen system, checks every piece while it downloads, and starts it as the Wi-Fi client does.

The manifest is manifest.json in that folder:

    {
      "version": 1,
      "kind": "boot-anything-cloud",
      "written": "2026-12-30T18:00:00Z",
      "sections": ["Run"],
      "systems": [ the systems of /boot/wifi.json (see wifi.py), each "url" naming a file below ],
      "files": {
        "systems/ubuntu/squashfs-3f2a9c1b7d4e5f60": {
          "id": "...",              the file at the service, for downloading it
          "bytes": 314847232,
          "sha256": "...",          of the whole file
          "piece_bytes": 33554432,
          "pieces": ["...", ...]    SHA-256 of each piece, which the PC checks as each one arrives
        }
      }
    }

A file's name ends in the start of its SHA-256, so a changed file is a new file: a PC that read the
previous manifest still finds complete files, nothing is uploaded twice, and old files are deleted
once the new manifest is written.

Tokens are kept in data/cloud-token.json, and the cloud's own Ubuntu password in data/cloud.json;
only the owner of those files may read them. Nothing here logs tokens or upload addresses.
"""

from __future__ import annotations

import abc
import enum
import hashlib
import http.client
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Collection, Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from . import wifi
from .catalog import BY_ID
from .menu import format_size, render_seed
from .settings import Settings

log = logging.getLogger(__name__)

APPS_FILE = Path(os.environ.get("BOOT_ANYTHING_CLOUD_APPS") or Path(__file__).with_name("cloud_apps.json"))
FORMAT_VERSION = 1
MANIFEST_KIND = "boot-anything-cloud"
MANIFEST_NAME = "manifest.json"
FOLDER_NAME = "Boot-Anything"
GOOGLE_FOLDER_TYPE = "application/vnd.google-apps.folder"
MANIFEST_PROPERTY = ("boot_anything", "manifest")
PIECE_BYTES = 32 * 1024 * 1024
CHUNK_BYTES = 32 * 327_680
"""10 MiB: a multiple of OneDrive's 320 KiB and of Google's 256 KiB, as both ask for."""
NAME_HASH_DIGITS = 16
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
SLOW_DOWN_S = 5
REFRESH_EARLY_S = 120
TIMEOUT_S = 60
RETRIES = 6
MAX_WAIT_S = 300
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
RATE_LIMIT_REASONS = (b'"rateLimitExceeded"', b'"userRateLimitExceeded"')
"""Google also says 'too many requests' with 403 and one of these reasons."""
CHECK_INTERVAL_S = 60
"""How often the worker looks for changed systems, and tries again after a failed upload."""
SECTION = "Run"


class CloudError(Exception):
    """A problem that the website shows as it is."""


class NetworkError(CloudError):
    pass


class SignedOutError(CloudError):
    """The service no longer accepts the stored tokens."""


class SessionGoneError(CloudError):
    """The upload session expired or was cancelled; the file starts again from its beginning."""


class StoppedError(Exception):
    """The work was cancelled, by signing out, a new choice, or Boot-Anything stopping."""


class Service(enum.Enum):
    ONEDRIVE = "onedrive"
    GOOGLE = "google"


class Waiting(enum.Enum):
    """The person has not answered the sign-in yet."""

    PENDING = "pending"
    SLOW_DOWN = "slow_down"


class UploadState(enum.Enum):
    IDLE = "idle"
    CHECKING = "checking"
    UPLOADING = "uploading"
    DONE = "done"
    FAILED = "failed"


# The two services


@dataclass(frozen=True)
class App:
    """Boot-Anything's registration at one service, from cloud_apps.json. The same file goes into
    the PC's small Linux, so both sides sign in with the same app and see the same folder."""

    service: Service
    label: str
    client_id: str
    scope: str
    device_code_url: str
    token_url: str
    api_url: str
    revoke_url: str = ""
    upload_url: str = ""
    client_secret: str = field(default="", repr=False)
    """Google asks for it, and says that apps on devices cannot keep it secret."""

    @property
    def is_set_up(self) -> bool:
        return bool(self.client_id)


def load_apps(path: Path) -> dict[Service, App]:
    raw = json.loads(path.read_text())
    names = ("label", "client_id", "scope", "device_code_url", "token_url", "api_url", "revoke_url", "upload_url",
             "client_secret")
    return {service: App(service, **{name: str(raw[service.value].get(name, "")) for name in names})
            for service in Service}


# Requests


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Message
    body: bytes

    def json(self) -> dict[str, Any]:
        try:
            value = json.loads(self.body or b"{}")
        except ValueError as error:
            raise CloudError(f"The service answered {self.status} with something that is not JSON.") from error
        return value if isinstance(value, dict) else {}

    def describe(self) -> str:
        """The service's own words about an error, for the website."""
        try:
            value = self.json()
        except CloudError:
            return f"it answered {self.status}"
        error = value.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or self.status)
        return str(value.get("error_description") or error or f"it answered {self.status}")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by hand, so that a token never goes to another address."""

    def redirect_request(self, *_: Any) -> None:
        return None


def _is_busy(answer: Answer) -> bool:
    """Whether the service asks to try again later."""
    return answer.status in RETRY_STATUSES or answer.status == 403 and any(
        reason in answer.body for reason in RATE_LIMIT_REASONS)


def _retry_wait_s(answer: Answer, attempt: int) -> float:
    try:
        wait_s = float(answer.headers.get("Retry-After", ""))
    except ValueError:
        wait_s = 2.0 ** attempt
    return min(max(wait_s, 0.0), MAX_WAIT_S)


class Http:
    """Requests that wait as asked after 429 and 5xx answers, and stop when `cancelled` is set."""

    def __init__(self, cancelled: threading.Event) -> None:
        self.cancelled = cancelled
        self._opener = urllib.request.build_opener(_NoRedirects)

    def check(self) -> None:
        if self.cancelled.is_set():
            raise StoppedError

    def wait(self, seconds: float) -> None:
        if self.cancelled.wait(seconds):
            raise StoppedError

    def send(self, method: str, url: str, headers: dict[str, str] | None = None, body: bytes = b"") -> Answer:
        for attempt in range(RETRIES):
            self.check()
            answer = self._send_once(method, url, headers or {}, body)
            if not _is_busy(answer):
                return answer
            wait_s = _retry_wait_s(answer, attempt)
            log.info("Cloud: %s asks to wait %.0f s (%s)", urlsplit(url).netloc, wait_s, answer.status)
            self.wait(wait_s)
        return answer

    def _send_once(self, method: str, url: str, headers: dict[str, str], body: bytes) -> Answer:
        request = urllib.request.Request(url, data=body if method in ("POST", "PUT", "PATCH") else None,
                                         headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=TIMEOUT_S) as response:
                return Answer(response.status, response.headers, response.read())
        except urllib.error.HTTPError as error:
            with error:
                return Answer(error.code, error.headers, error.read())
        except (OSError, http.client.HTTPException) as error:
            # Only the host: the rest of an upload address works like a password.
            raise NetworkError(f"{urlsplit(url).netloc} cannot be reached ({getattr(error, 'reason', error)}).") from error


def _form(values: dict[str, str]) -> tuple[dict[str, str], bytes]:
    return {"Content-Type": "application/x-www-form-urlencoded"}, urlencode(values).encode()


def _json_body(value: dict[str, Any]) -> tuple[dict[str, str], bytes]:
    return {"Content-Type": "application/json"}, json.dumps(value).encode()


# Signing in


@dataclass(frozen=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    """Seconds since 1970, because the tokens outlive restarts."""


@dataclass(frozen=True)
class DeviceCode:
    user_code: str
    verification_url: str
    interval_s: float
    expires_at: float
    device_code: str = field(repr=False)


def _client(app: App) -> dict[str, str]:
    values = {"client_id": app.client_id}
    if app.client_secret:
        values["client_secret"] = app.client_secret
    return values


def request_device_code(http: Http, app: App) -> DeviceCode:
    headers, body = _form({"client_id": app.client_id, "scope": app.scope})
    answer = http.send("POST", app.device_code_url, headers, body)
    if answer.status != 200:
        raise CloudError(f"{app.label} did not give a sign-in code: {answer.describe()}.")
    value = answer.json()
    return DeviceCode(
        str(value["user_code"]), str(value.get("verification_uri") or value.get("verification_url")),
        float(value.get("interval") or 5), time.time() + float(value["expires_in"]), str(value["device_code"]))


def _tokens(value: dict[str, Any], previous_refresh_token: str = "") -> Tokens:
    if not value.get("access_token"):
        raise CloudError("The service answered without a token.")
    return Tokens(str(value["access_token"]), str(value.get("refresh_token") or previous_refresh_token),
                  time.time() + float(value.get("expires_in") or 3600))


def poll_device_code(http: Http, app: App, code: DeviceCode) -> Tokens | Waiting:
    """Ask once whether the person approved. Raises CloudError when they declined or the code expired."""
    headers, body = _form({**_client(app), "device_code": code.device_code, "grant_type": DEVICE_GRANT})
    answer = http.send("POST", app.token_url, headers, body)
    if answer.status == 200:
        return _tokens(answer.json())
    error = str(answer.json().get("error", ""))
    if error == "authorization_pending":
        return Waiting.PENDING
    if error == "slow_down":
        return Waiting.SLOW_DOWN
    if error in ("access_denied", "authorization_declined"):
        raise CloudError(f"The sign-in to {app.label} was declined.")
    if error in ("expired_token", "code_expired"):
        raise CloudError(f"The code for {app.label} expired before anyone typed it. Ask for a new one.")
    raise CloudError(f"{app.label} refused the sign-in: {answer.describe()}.")


def refresh_tokens(http: Http, app: App, tokens: Tokens) -> Tokens:
    headers, body = _form({**_client(app), "refresh_token": tokens.refresh_token, "grant_type": "refresh_token"})
    answer = http.send("POST", app.token_url, headers, body)
    if answer.status in (400, 401):
        raise SignedOutError(f"{app.label} no longer accepts this sign-in ({answer.describe()}). Sign in again.")
    if answer.status != 200:
        raise CloudError(f"{app.label} did not renew the sign-in: {answer.describe()}.")
    return _tokens(answer.json(), tokens.refresh_token)


def revoke_tokens(http: Http, app: App, tokens: Tokens) -> bool:
    """End the sign-in at the service. False where the service offers no way to (OneDrive)."""
    if not app.revoke_url:
        return False
    headers, body = _form({"token": tokens.refresh_token})
    answer = http.send("POST", app.revoke_url, headers, body)
    if answer.status not in (200, 400):  # 400: it was revoked already.
        raise CloudError(f"{app.label} did not end the sign-in: {answer.describe()}.")
    return True


def write_private(path: Path, text: str) -> None:
    """Replace a file in one step, readable only by its owner."""
    new = path.with_name(path.name + ".new")
    descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write(text)
    os.chmod(new, 0o600)
    new.replace(path)


class Account:
    """Calls to a service's API with fresh tokens, stored by `save` after each renewal."""

    def __init__(self, http: Http, app: App, tokens: Tokens, save: Callable[[Tokens], None]) -> None:
        self.http = http
        self.app = app
        self._tokens = tokens
        self._save = save

    def _renew(self) -> None:
        self._tokens = refresh_tokens(self.http, self.app, self._tokens)
        self._save(self._tokens)

    def send(self, method: str, url: str, headers: dict[str, str] | None = None, body: bytes = b"") -> Answer:
        if time.time() > self._tokens.expires_at - REFRESH_EARLY_S:
            self._renew()
        answer = self.http.send(method, url, {**(headers or {}), "Authorization": f"Bearer {self._tokens.access_token}"}, body)
        if answer.status == 401:
            self._renew()
            answer = self.http.send(method, url, {**(headers or {}), "Authorization": f"Bearer {self._tokens.access_token}"}, body)
        if answer.status == 401:
            raise SignedOutError(f"{self.app.label} no longer accepts this sign-in. Sign in again.")
        return answer


# The folders


@dataclass(frozen=True)
class Upload:
    """Where an upload stands: the next byte the service wants, or the file's id once complete."""

    offset: int
    file_id: str = ""


class Drive(abc.ABC):
    def __init__(self, account: Account) -> None:
        self.account = account
        self.label = account.app.label

    def _api(self, path: str) -> str:
        return self.account.app.api_url + path

    def _expect(self, answer: Answer, doing: str, statuses: Collection[int] = (200,)) -> Answer:
        if answer.status == 507 or answer.status >= 400 and b"storageQuotaExceeded" in answer.body:
            raise CloudError(f"Your {self.label} is full.")
        if answer.status not in statuses:
            raise CloudError(f"{self.label} did not {doing}: {answer.describe()}.")
        return answer

    @abc.abstractmethod
    def describe_account(self) -> str:
        """The name and address of the account, as the service shows them."""

    @abc.abstractmethod
    def free_bytes(self) -> int | None:
        """Free space, or None when the account has no limit."""

    @abc.abstractmethod
    def read_manifest(self) -> dict[str, Any] | None:
        """The manifest in the folder, or None when there is none yet."""

    @abc.abstractmethod
    def has_file(self, file_id: str, size: int) -> bool:
        """Whether the file is still there, whole, and not in the bin."""

    @abc.abstractmethod
    def start_upload(self, name: str, size: int) -> str:
        """A new upload session for a file in the folder, by its address."""

    @abc.abstractmethod
    def query_upload(self, session: str, size: int) -> Upload:
        """How far the service has a session. SessionGoneError when it no longer knows it."""

    @abc.abstractmethod
    def send_chunk(self, session: str, data: bytes, offset: int, size: int) -> Upload:
        """Send `data` from `offset` of a file of `size` bytes."""

    @abc.abstractmethod
    def write_manifest(self, data: bytes) -> None:
        pass

    @abc.abstractmethod
    def delete(self, file_id: str) -> None:
        pass


def _content_range(offset: int, length: int, size: int) -> str:
    return f"bytes {offset}-{offset + length - 1}/{size}"


class OneDrive(Drive):
    """Files in the app folder, which OneDrive names after the app: Apps/Boot-Anything."""

    def _path(self, name: str) -> str:
        return self._api(f"/me/drive/special/approot:/{quote(name)}:")

    def describe_account(self) -> str:
        drive = self._expect(self.account.send("GET", self._api("/me/drive")), "show the account").json()
        user = drive.get("owner", {}).get("user", {})
        return str(user.get("displayName") or user.get("email") or "OneDrive")

    def free_bytes(self) -> int | None:
        drive = self._expect(self.account.send("GET", self._api("/me/drive?$select=quota")), "show its free space").json()
        remaining = drive.get("quota", {}).get("remaining")
        return None if remaining is None else int(remaining)

    def read_manifest(self) -> dict[str, Any] | None:
        answer = self.account.send("GET", self._path(MANIFEST_NAME) + "/content")
        if answer.status == 404:
            return None
        if answer.status in (301, 302, 303, 307):
            # A ready-made download address, which needs no token.
            answer = self.account.http.send("GET", str(answer.headers.get("Location")))
        return self._expect(answer, "give the manifest").json()

    def has_file(self, file_id: str, size: int) -> bool:
        answer = self.account.send("GET", self._api(f"/me/drive/items/{quote(file_id)}?$select=id,size,deleted"))
        if answer.status == 404:
            return False
        item = self._expect(answer, "show a file").json()
        return item.get("size") == size and "deleted" not in item

    def start_upload(self, name: str, size: int) -> str:
        headers, body = _json_body({"item": {"@microsoft.graph.conflictBehavior": "replace"}})
        answer = self.account.send("POST", self._path(name) + "/createUploadSession", headers, body)
        return str(self._expect(answer, "start an upload").json()["uploadUrl"])

    def _upload(self, answer: Answer) -> Upload:
        if answer.status in (404, 410):
            raise SessionGoneError(f"{self.label} ended the upload session.")
        value = self._expect(answer, "take the upload", (200, 201, 202)).json()
        if "id" in value:  # The whole file is there; otherwise this is the session.
            return Upload(-1, str(value["id"]))
        ranges = value.get("nextExpectedRanges") or ["0-"]
        return Upload(int(str(ranges[0]).split("-")[0]))

    def query_upload(self, session: str, size: int) -> Upload:
        # The upload address carries its own permission, and refuses tokens.
        return self._upload(self.account.http.send("GET", session))

    def send_chunk(self, session: str, data: bytes, offset: int, size: int) -> Upload:
        headers = {"Content-Range": _content_range(offset, len(data), size), "Content-Type": "application/octet-stream"}
        answer = self.account.http.send("PUT", session, headers, data)
        if answer.status == 416:  # It has those bytes already.
            return self.query_upload(session, size)
        return self._upload(answer)

    def write_manifest(self, data: bytes) -> None:
        upload(self, self.account.http, self.start_upload(MANIFEST_NAME, len(data)), lambda offset, length: data[offset:offset + length],
               len(data), lambda _: None)

    def delete(self, file_id: str) -> None:
        self._expect(self.account.send("DELETE", self._api(f"/me/drive/items/{quote(file_id)}")), "delete a file", (204, 404))


class GoogleDrive(Drive):
    """Files in the folder Boot-Anything of My Drive. With the drive.file scope, Boot-Anything sees only
    the files that its own apps made, and every file name is its whole name, such as systems/ubuntu/vmlinuz-…"""

    def __init__(self, account: Account, folder_id: str = "") -> None:
        super().__init__(account)
        self.folder_id = folder_id

    def _find(self, query: str) -> list[dict[str, Any]]:
        parameters = urlencode({"q": f"{query} and trashed=false", "orderBy": "modifiedTime desc",
                                "fields": "files(id)", "spaces": "drive"})
        answer = self._expect(self.account.send("GET", self._api(f"/files?{parameters}")), "list files")
        return list(answer.json().get("files", []))

    def _about(self) -> dict[str, Any]:
        return self._expect(self.account.send("GET", self._api("/about?fields=user,storageQuota")), "show the account").json()

    def describe_account(self) -> str:
        user = self._about().get("user", {})
        return " ".join(part for part in (user.get("displayName"), f"({user['emailAddress']})" if user.get("emailAddress") else "")
                        if part) or "Google Drive"

    def free_bytes(self) -> int | None:
        quota = self._about().get("storageQuota", {})
        return None if "limit" not in quota else int(quota["limit"]) - int(quota.get("usage", 0))

    def find_folder(self) -> str:
        """The folder's id; it is made when it is not there."""
        if self.folder_id and self.has_file(self.folder_id, -1):
            return self.folder_id
        found = self._find(f"name = '{FOLDER_NAME}' and mimeType = '{GOOGLE_FOLDER_TYPE}' and 'root' in parents")
        if found:
            self.folder_id = str(found[0]["id"])
        else:
            headers, body = _json_body({"name": FOLDER_NAME, "mimeType": GOOGLE_FOLDER_TYPE})
            answer = self.account.send("POST", self._api("/files?fields=id"), headers, body)
            self.folder_id = str(self._expect(answer, "make the folder").json()["id"])
        return self.folder_id

    def _manifest_id(self) -> str:
        key, value = MANIFEST_PROPERTY
        found = self._find(f"appProperties has {{ key='{key}' and value='{value}' }}")
        return str(found[0]["id"]) if found else ""

    def read_manifest(self) -> dict[str, Any] | None:
        file_id = self._manifest_id()
        if not file_id:
            return None
        return self._expect(self.account.send("GET", self._api(f"/files/{quote(file_id)}?alt=media")), "give the manifest").json()

    def has_file(self, file_id: str, size: int) -> bool:
        answer = self.account.send("GET", self._api(f"/files/{quote(file_id)}?fields=id,size,trashed"))
        if answer.status == 404:
            return False
        item = self._expect(answer, "show a file").json()
        return not item.get("trashed") and (size < 0 or int(item.get("size", -1)) == size)

    def _start(self, method: str, path: str, metadata: dict[str, Any], size: int) -> str:
        headers, body = _json_body(metadata)
        headers["X-Upload-Content-Length"] = str(size)
        answer = self.account.send(method, self.account.app.upload_url + path, headers, body)
        return str(self._expect(answer, "start an upload").headers.get("Location"))

    def start_upload(self, name: str, size: int) -> str:
        return self._start("POST", "/files?uploadType=resumable&fields=id",
                           {"name": name, "parents": [self.find_folder()]}, size)

    def _upload(self, answer: Answer) -> Upload:
        if answer.status in (200, 201):
            return Upload(-1, str(answer.json()["id"]))
        if answer.status in (404, 410):
            raise SessionGoneError(f"{self.label} ended the upload session.")
        self._expect(answer, "take the upload", (308,))
        received = str(answer.headers.get("Range") or "")  # bytes=0-1234
        return Upload(int(received.rpartition("-")[2]) + 1 if received else 0)

    def query_upload(self, session: str, size: int) -> Upload:
        return self._upload(self.account.send("PUT", session, {"Content-Range": f"bytes */{size}"}))

    def send_chunk(self, session: str, data: bytes, offset: int, size: int) -> Upload:
        headers = {"Content-Range": _content_range(offset, len(data), size), "Content-Type": "application/octet-stream"}
        return self._upload(self.account.send("PUT", session, headers, data))

    def write_manifest(self, data: bytes) -> None:
        file_id = self._manifest_id()
        key, value = MANIFEST_PROPERTY
        session = (self._start("PATCH", f"/files/{quote(file_id)}?uploadType=resumable&fields=id", {}, len(data)) if file_id
                   else self._start("POST", "/files?uploadType=resumable&fields=id",
                                    {"name": MANIFEST_NAME, "parents": [self.find_folder()], "appProperties": {key: value}},
                                    len(data)))
        upload(self, self.account.http, session, lambda offset, length: data[offset:offset + length], len(data), lambda _: None)

    def delete(self, file_id: str) -> None:
        # Deleting, unlike moving to the bin, frees the space at once.
        self._expect(self.account.send("DELETE", self._api(f"/files/{quote(file_id)}")), "delete a file", (204, 404))


def upload(drive: Drive, http: Http, session: str, read: Callable[[int, int], bytes], size: int,
           on_progress: Callable[[int], None]) -> str:
    """Send a file through an upload session, from wherever the service has it, and return its id.
    After a broken connection, ask the service how far it got and go on from there: at once the
    first time, because one broken connection is common, then waiting longer each time."""
    state: Upload | None = None
    failures = 0
    while state is None or not state.file_id:
        http.check()
        try:
            if state is None:
                state = drive.query_upload(session, size)
                continue
            on_progress(state.offset)
            state = drive.send_chunk(session, read(state.offset, min(CHUNK_BYTES, size - state.offset)), state.offset, size)
            failures = 0
        except NetworkError as error:
            failures += 1
            if failures >= RETRIES:
                raise
            log.info("Cloud: %s; going on", error)
            http.wait(0 if failures == 1 else 2.0 ** (failures - 2))
            state = None
    on_progress(size)
    return state.file_id


# What goes into the folder


@dataclass(frozen=True)
class Digest:
    bytes: int
    sha256: str
    pieces: tuple[str, ...]


def digest_chunks(chunks: Iterator[bytes]) -> Digest:
    whole, piece, pieces, size, in_piece = hashlib.sha256(), hashlib.sha256(), [], 0, 0
    for chunk in chunks:
        while chunk:
            part, chunk = chunk[:PIECE_BYTES - in_piece], chunk[PIECE_BYTES - in_piece:]
            whole.update(part)
            piece.update(part)
            size += len(part)
            in_piece += len(part)
            if in_piece == PIECE_BYTES:
                pieces.append(piece.hexdigest())
                piece, in_piece = hashlib.sha256(), 0
    if in_piece or not pieces:
        pieces.append(piece.hexdigest())
    return Digest(size, whole.hexdigest(), tuple(pieces))


def _read_chunks(path: Path) -> Iterator[bytes]:
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            yield chunk


@dataclass(frozen=True)
class Source:
    """A file that the manifest names: a file of this server, or text made for the cloud."""

    url: str
    path: Path | None = None
    text: bytes = b""

    def read(self, offset: int, length: int) -> bytes:
        if self.path is None:
            return self.text[offset:offset + length]
        with self.path.open("rb") as file:
            file.seek(offset)
            return file.read(length)

    def fingerprint(self) -> str:
        """Changes whenever the content may have, without reading it."""
        if self.path is None:
            return hashlib.sha256(self.text).hexdigest()
        status = self.path.stat()
        return f"{self.path}:{status.st_size}:{status.st_mtime_ns}"


@dataclass(frozen=True)
class Plan:
    systems: tuple[wifi.WifiSystem, ...]
    sources: tuple[Source, ...]


def cloud_settings(settings: Settings, systems: Collection[str], password: str) -> Settings:
    return replace(settings, systems=tuple(systems), password=password, show_password=False)


def plan_folder(settings: Settings, ready: Collection[str], systems_folder: Path, chosen: Collection[str],
                password: str) -> Plan:
    """The systems for the cloud and the files they need, with the cloud's own password."""
    own = cloud_settings(settings, [system_id for system_id in wifi.UBUNTU_SYSTEMS if system_id in chosen], password)
    systems, sources = [], {}
    for system in wifi.wifi_systems(own, ready, systems_folder):
        if system.id not in wifi.UBUNTU_SYSTEMS:
            continue  # Systems of your own load from your own network.
        urls = [system.kernel.url, *(initrd.url for initrd in system.initrds), *(f.url for f in system.files if f.url)]
        for url in urls:
            sources[url] = _source(url, own, systems_folder)
        total_mb = sum(item.bytes for item in (system.kernel, *system.initrds, *system.files)) // 1_000_000
        facts = tuple(("Loads from", f"Your cloud, {format_size(total_mb)}") if name == "Loads from" else (name, value)
                      for name, value in system.facts)
        systems.append(replace(
            system, facts=facts + (("Log in", "ubuntu, with the password chosen for the cloud"),),
            description=f"{BY_ID[system.id].description} It runs without a network connection once it has started."))
    return Plan(tuple(systems), tuple(sources.values()))


def _source(url: str, settings: Settings, systems_folder: Path) -> Source:
    folder, _, name = url.partition("/")
    if folder == "systems":
        return Source(url, systems_folder / name)
    text = render_seed(name, settings) if folder == "seed" else None
    if text is None:
        raise CloudError(f"Boot-Anything cannot put {url} into the cloud.")
    return Source(url, text=text.encode())


def cloud_name(url: str, digest: Digest) -> str:
    return f"{url}-{digest.sha256[:NAME_HASH_DIGITS]}"


def render_manifest(plan: Plan, digests: dict[str, Digest], ids: dict[str, str], written: datetime) -> dict[str, Any]:
    names = {source.url: cloud_name(source.url, digests[source.url]) for source in plan.sources}

    def rename(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: names.get(item, item) if key == "url" and isinstance(item, str) else rename(item)
                    for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [rename(item) for item in value]
        return value

    return {
        "version": FORMAT_VERSION,
        "kind": MANIFEST_KIND,
        "written": written.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sections": list(dict.fromkeys(system.section for system in plan.systems)),
        "systems": [rename(asdict(system)) for system in plan.systems],
        "files": {names[url]: {"id": ids[names[url]], "bytes": digest.bytes, "sha256": digest.sha256,
                               "piece_bytes": PIECE_BYTES, "pieces": list(digest.pieces)}
                  for url, digest in digests.items()},
    }


def stored_files(manifest: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The files that a manifest in the cloud names, if it is one that Boot-Anything wrote."""
    if not manifest or manifest.get("kind") != MANIFEST_KIND or manifest.get("version") != FORMAT_VERSION:
        return {}
    files = manifest.get("files")
    return {str(name): entry for name, entry in files.items() if isinstance(entry, dict)} if isinstance(files, dict) else {}


# Filling the folder


@dataclass(frozen=True)
class Progress:
    state: UploadState = UploadState.IDLE
    file: str = ""
    done_bytes: int = 0
    total_bytes: int = 0
    error: str = ""
    finished_at: float = 0


class Folder:
    """One run of filling the folder: what to upload, the uploads, the manifest, deleting old files.

    `uploads` holds, by file name, {"session": address} while a file is on its way and {"id": id}
    once it is complete, until the manifest names it. `save_uploads` stores it, so that a restart
    goes on where the last run stopped."""

    def __init__(self, drive: Drive, http: Http, uploads: dict[str, dict[str, str]], save_uploads: Callable[[], None],
                 report: Callable[[Progress], None]) -> None:
        self.drive = drive
        self.http = http
        self.uploads = uploads
        self.save_uploads = save_uploads
        self.report = report

    def fill(self, plan: Plan, digests: dict[str, Digest]) -> None:
        old = stored_files(self.drive.read_manifest())
        ids, missing = {}, []
        for source in plan.sources:
            name, digest = cloud_name(source.url, digests[source.url]), digests[source.url]
            found = str((old.get(name) or self.uploads.get(name) or {}).get("id") or "")
            if found and self.drive.has_file(found, digest.bytes):
                ids[name] = found
            else:
                missing.append((name, source, digest))
        total = sum(digest.bytes for _, _, digest in missing)
        self._check_space(total)
        done = 0
        for name, source, digest in missing:
            ids[name] = self._upload(name, source, digest, lambda offset, done=done: self.report(
                Progress(UploadState.UPLOADING, name, done + offset, total)))
            done += digest.bytes
        manifest = render_manifest(plan, digests, ids, datetime.now(timezone.utc))
        self.drive.write_manifest(json.dumps(manifest, indent=1).encode() + b"\n")
        unused = {name: entry.get("id") for name, entry in (*old.items(), *self.uploads.items()) if name not in ids}
        for name, file_id in unused.items():
            if file_id:
                self.drive.delete(str(file_id))
                log.info("Cloud: deleted %s, which no system needs any more", name)
        self.uploads.clear()
        self.save_uploads()

    def _check_space(self, needed: int) -> None:
        if not needed:
            return
        free = self.drive.free_bytes()
        if free is not None and needed > free:
            raise CloudError(f"Your {self.drive.label} has {format_size(free // 1_000_000)} free, and these systems "
                             f"need {format_size(needed // 1_000_000)}. Free up space there, or choose fewer systems.")

    def _upload(self, name: str, source: Source, digest: Digest, on_progress: Callable[[int], None]) -> str:
        for _ in range(2):
            if "session" not in self.uploads.get(name, {}):
                self.uploads[name] = {"session": self.drive.start_upload(name, digest.bytes)}
                self.save_uploads()
            try:
                file_id = upload(self.drive, self.http, self.uploads[name]["session"], source.read, digest.bytes, on_progress)
            except SessionGoneError:
                log.info("Cloud: the upload session of %s ended; starting that file again", name)
                del self.uploads[name]
                continue
            self.uploads[name] = {"id": file_id}
            self.save_uploads()
            log.info("Cloud: uploaded %s", name)
            return file_id
        raise CloudError(f"{self.drive.label} ended the upload of {name} twice.")


# What the website works with


@dataclass(frozen=True)
class SignIn:
    service: Service
    code: DeviceCode
    error: str = ""


def _drive(app: App, account: Account, google_folder: str) -> Drive:
    return OneDrive(account) if app.service is Service.ONEDRIVE else GoogleDrive(account, google_folder)


class Cloud:
    """The website's card 'Your cloud': signing in and out, the choice of systems, and a thread that
    keeps the folder in step with them."""

    def __init__(self, folder: Path, systems_folder: Path, offer: Callable[[], tuple[Settings | None, Collection[str]]],
                 apps_file: Path = APPS_FILE) -> None:
        """`offer` gives the server's settings and the systems that are ready on it."""
        self.apps = load_apps(apps_file)
        self._systems_folder = systems_folder
        self._offer = offer
        self._state_file = folder / "cloud.json"
        self._token_file = folder / "cloud-token.json"
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._cancel = threading.Event()
        """Set to end the upload under way, because what it uploads is no longer wanted."""
        self._sign_in: SignIn | None = None
        self._progress = Progress()
        self._stored: dict[str, Any] = json.loads(self._state_file.read_text()) if self._state_file.exists() else {}
        self._tokens = self._load_tokens()

    # Stored state

    def _load_tokens(self) -> Tokens | None:
        if not self._token_file.exists():
            return None
        os.chmod(self._token_file, 0o600)
        value = json.loads(self._token_file.read_text())
        return Tokens(value["access_token"], value["refresh_token"], float(value["expires_at"]))

    def _save_tokens(self, tokens: Tokens) -> None:
        with self._lock:
            self._tokens = tokens
            write_private(self._token_file, json.dumps(asdict(tokens)))

    def _save(self) -> None:
        with self._lock:
            write_private(self._state_file, json.dumps(self._stored, indent=1))

    @property
    def _app(self) -> App | None:
        service = self._stored.get("service")
        return self.apps[Service(service)] if service and self._tokens else None

    # The thread

    def start(self) -> None:
        threading.Thread(target=self._run, name="cloud", daemon=True).start()

    def stop(self) -> None:
        self._stopped.set()
        self._cancel.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stopped.is_set():
            wait_s = CHECK_INTERVAL_S
            try:
                if self._sign_in and not self._sign_in.error:
                    wait_s = self._poll()
                elif self._app and self._wants_upload():
                    self._fill()
            except StoppedError:
                pass
            except Exception:  # The thread must survive, and the log says what went wrong.
                log.exception("Cloud: something unexpected went wrong")
            self._wake.wait(wait_s)
            self._wake.clear()

    def _poll(self) -> float:
        with self._lock:
            sign_in = self._sign_in
        if sign_in is None:
            return 0
        app = self.apps[sign_in.service]
        try:
            result = poll_device_code(Http(self._stopped), app, sign_in.code)
        except CloudError as error:
            with self._lock:
                if self._sign_in is sign_in:
                    self._sign_in = replace(sign_in, error=str(error))
            return CHECK_INTERVAL_S
        if result is Waiting.SLOW_DOWN:
            with self._lock:
                self._sign_in = sign_in = replace(sign_in, code=replace(sign_in.code, interval_s=sign_in.code.interval_s + SLOW_DOWN_S))
        if isinstance(result, Waiting):
            return sign_in.code.interval_s
        self._signed_in(app, result)
        return 0

    def _signed_in(self, app: App, tokens: Tokens) -> None:
        with self._lock:
            self._sign_in = None
            if self._stored.get("service") != app.service.value:
                # Another account: nothing of the last one carries over.
                self._stored = {key: value for key, value in self._stored.items() if key in ("systems", "password", "digests")}
            self._stored["service"] = app.service.value
            self._stored.pop("uploaded", None)
            self._save_tokens(tokens)
        drive = _drive(app, Account(Http(self._stopped), app, tokens, self._save_tokens), "")
        try:
            account = drive.describe_account()
        except CloudError as error:
            log.warning("Cloud: %s", error)
            account = app.label
        with self._lock:
            self._stored["account"] = account
            self._save()
        log.info("Cloud: signed in to %s", app.label)

    def _plan(self) -> Plan | None:
        settings, ready = self._offer()
        if settings is None or "password" not in self._stored:
            return None
        return plan_folder(settings, ready, self._systems_folder, self._stored.get("systems", []), self._stored["password"])

    def _fingerprint(self, plan: Plan) -> str:
        return hashlib.sha256(json.dumps([self._stored.get("service"), [asdict(system) for system in plan.systems],
                                          [source.fingerprint() for source in plan.sources]]).encode()).hexdigest()

    def _wants_upload(self) -> bool:
        plan = self._plan()
        return plan is not None and self._stored.get("uploaded") != self._fingerprint(plan)

    def _digest(self, source: Source) -> Digest:
        """The checksums of a file, read once per version of it."""
        key = source.fingerprint()
        with self._lock:
            value = self._stored.get("digests", {}).get(key)
        if value is None:
            value = asdict(digest_chunks(_read_chunks(source.path) if source.path else iter((source.text,))))
            with self._lock:
                self._stored.setdefault("digests", {})[key] = value
        return Digest(value["bytes"], value["sha256"], tuple(value["pieces"]))

    def _fill(self) -> None:
        with self._lock:
            app, tokens, plan = self._app, self._tokens, self._plan()
            self._cancel = cancel = threading.Event()
        if app is None or tokens is None or plan is None:
            return
        fingerprint = self._fingerprint(plan)
        self._report(Progress(UploadState.CHECKING))
        http = Http(cancel)
        try:
            digests = {source.url: self._digest(source) for source in plan.sources}
            with self._lock:
                self._stored["digests"] = {source.fingerprint(): asdict(digests[source.url]) for source in plan.sources}
                self._save()
                uploads = dict(self._stored.get("uploads", {}))
                drive = _drive(app, Account(http, app, tokens, self._save_tokens), self._stored.get("google_folder", ""))
            Folder(drive, http, uploads, lambda: self._keep_uploads(uploads), self._report).fill(plan, digests)
        except SignedOutError as error:
            self._forget_sign_in()
            return self._report(Progress(UploadState.FAILED, error=str(error)))
        except CloudError as error:
            log.warning("Cloud: %s", error)
            return self._report(Progress(UploadState.FAILED, error=str(error)))
        with self._lock:
            if isinstance(drive, GoogleDrive):
                self._stored["google_folder"] = drive.folder_id
            self._stored["uploaded"] = fingerprint
            self._save()
        self._report(Progress(UploadState.DONE, finished_at=time.time()))

    def _keep_uploads(self, uploads: dict[str, dict[str, str]]) -> None:
        with self._lock:
            self._stored["uploads"] = dict(uploads)
            self._save()

    def _report(self, progress: Progress) -> None:
        with self._lock:
            self._progress = progress

    def _forget_sign_in(self) -> None:
        with self._lock:
            self._tokens = None
            self._token_file.unlink(missing_ok=True)
            for key in ("service", "account", "uploaded", "uploads", "google_folder"):
                self._stored.pop(key, None)
            self._save()

    # What the website does

    def sign_in(self, service: str) -> None:
        app = self.apps.get(Service(service)) if service in {item.value for item in Service} else None
        if app is None or not app.is_set_up:
            raise CloudError("Signing in to this service is not set up in this copy of Boot-Anything yet.")
        code = request_device_code(Http(threading.Event()), app)
        with self._lock:
            self._sign_in = SignIn(app.service, code)
        self._wake.set()

    def cancel_sign_in(self) -> None:
        with self._lock:
            self._sign_in = None

    def sign_out(self) -> None:
        """End the sign-in at the service where it can be ended, and forget it here."""
        with self._lock:
            app, tokens = self._app, self._tokens
            self._cancel.set()
        if app and tokens:
            try:
                revoke_tokens(Http(threading.Event()), app, tokens)
            except CloudError as error:
                log.warning("Cloud: %s", error)
        self._forget_sign_in()
        self._report(Progress())

    def choose(self, systems: Collection[str], password: str, server_password: str) -> None:
        """Choose the systems for the cloud, and the password of its Ubuntu; an empty one keeps the last."""
        password = password or self._stored.get("password", "")
        if not 8 <= len(password) <= 64 or not password.isprintable() or " " in password:
            raise CloudError("Use 8 to 64 letters, digits or symbols, without spaces, for the password.")
        if password == server_password:
            raise CloudError("Use a different password from the one of this server's Ubuntu: this one is stored in your cloud.")
        unknown = set(systems) - set(wifi.UBUNTU_SYSTEMS)
        if unknown:
            raise CloudError(f"These systems cannot start from the cloud: {', '.join(sorted(unknown))}.")
        with self._lock:
            self._stored["systems"] = [system_id for system_id in wifi.UBUNTU_SYSTEMS if system_id in systems]
            self._stored["password"] = password
            self._cancel.set()
            self._save()
        self._wake.set()

    def upload_again(self) -> None:
        with self._lock:
            self._stored.pop("uploaded", None)
            self._save()
        self._wake.set()

    def state(self) -> dict[str, Any]:
        settings, ready = self._offer()
        with self._lock:
            sign_in, progress, app = self._sign_in, self._progress, self._app
            password = self._stored.get("password", "")
            return {
                "services": [{"id": item.service.value, "label": item.label, "is_set_up": item.is_set_up}
                             for item in self.apps.values()],
                "service": app.service.value if app else None,
                "account": self._stored.get("account", "") if app else "",
                "sign_in": sign_in and {
                    "service": sign_in.service.value, "code": sign_in.code.user_code, "url": sign_in.code.verification_url,
                    "expires_at": sign_in.code.expires_at, "error": sign_in.error},
                "systems": self._stored.get("systems", []),
                "choices": [{"id": system_id, "label": BY_ID[system_id].label, "is_ready": system_id in ready}
                            for system_id in wifi.UBUNTU_SYSTEMS],
                "has_password": bool(password),
                "same_password": bool(settings and password and settings.password == password),
                "upload": {**asdict(progress), "state": progress.state.value},
                "is_uploaded": bool(self._stored.get("uploaded")),
            }
