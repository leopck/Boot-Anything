#!/usr/bin/env python3
"""A local server that answers like Microsoft's and Google's sign-in and file services, for tests.

    tests/cloud_stand_in.py --apps /tmp/cloud_apps.json [--port 8765]

writes an apps file that points Boot-Anything (BOOT_ANYTHING_CLOUD_APPS) and the PC's
boot-anything-cloud at this server, and keeps running. A sign-in code is approved with

    curl -d user_code=ABCD-EFGH -d answer=allow http://127.0.0.1:8765/approve      (or answer=deny)

What it does like the real services, as far as Boot-Anything uses them:

- Device sign-in (RFC 8628): pending, slow_down when asked too often, declined, expired; Google
  answers 428 and 403 as Google does, and asks for the client secret; it allows only the Drive
  scopes that Google allows for devices.
- Tokens that expire, are renewed with the refresh token, and can be revoked (Google).
- OneDrive's app folder by path, upload sessions whose address refuses tokens, fragments in
  multiples of 320 KiB, nextExpectedRanges, downloads through a redirect to a ready-made address.
- Google Drive's files with drive.file: only files that this app made are visible, resumable
  uploads with 308 and Range, chunks in multiples of 256 KiB, appProperties, alt=media.
- Faults on request: 429 with Retry-After, connections that break in the middle of a chunk,
  expired tokens, forgotten upload sessions, a full account.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

ONEDRIVE_CLIENT = "stand-in-onedrive"
GOOGLE_CLIENTS = {"stand-in-google": "stand-in-secret", "stand-in-google-pc": "stand-in-pc-secret"}
"""Two clients of one project, as Boot-Anything registers them: the website's and the PCs'."""
GOOGLE_CLIENT, GOOGLE_PC_CLIENT = GOOGLE_CLIENTS
ONEDRIVE_UNIT = 327_680
GOOGLE_UNIT = 262_144
GOOGLE_DEVICE_SCOPES = {"https://www.googleapis.com/auth/drive.file", "https://www.googleapis.com/auth/drive.appdata"}
FOLDER_TYPE = "application/vnd.google-apps.folder"


@dataclass
class Code:
    service: str
    user_code: str
    expires_at: float
    interval_s: float
    answer: str = ""  # "", "allow" or "deny"
    last_poll: float = 0


@dataclass
class Item:
    id: str
    service: str
    name: str
    data: bytes = b""
    parent: str = ""
    mime: str = "application/octet-stream"
    properties: dict[str, str] = field(default_factory=dict)
    modified: float = 0


@dataclass
class Session:
    service: str
    size: int
    name: str = ""
    parent: str = ""
    properties: dict[str, str] = field(default_factory=dict)
    file_id: str = ""
    data: bytearray = field(default_factory=bytearray)


class StandIn:
    def __init__(self, port: int = 0) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.stand_in = self  # type: ignore[attr-defined]
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.lock = threading.RLock()
        self.codes: dict[str, Code] = {}
        self.access: dict[str, tuple[str, float, str]] = {}  # token: service, expires_at, refresh token
        self.refresh: dict[str, str] = {}  # token: service
        self.revoked: list[str] = []
        self.items: dict[str, Item] = {}
        self.sessions: dict[str, Session] = {}
        self.quota_bytes = 15 * 10 ** 9
        self.code_lifetime_s = 900.0
        self.interval_s = 0.01
        """How often a sign-in may ask; main() sets what Google and Microsoft really ask for."""
        self.token_lifetime_s = 3600.0
        self.faults: list[str] = []
        """Each one applies once, to the next request it fits: "429", "500", "403" (Google's rate
        limit), "drop" (a chunk)."""
        self.on_chunk: Callable[[int], None] | None = None
        """Called with the number of bytes that a session has after each chunk."""
        self.requests: list[tuple[str, str, dict[str, str], bytes]] = []
        self._counter = itertools.count(1)

    # Running

    def start(self) -> StandIn:
        # A short poll, because stop() waits for it.
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def write_apps(self, path: Path) -> Path:
        path.write_text(json.dumps({
            "onedrive": {
                "label": "OneDrive", "client_id": ONEDRIVE_CLIENT, "client_secret": "",
                "scope": "Files.ReadWrite.AppFolder offline_access",
                "device_code_url": f"{self.url}/microsoft/devicecode", "token_url": f"{self.url}/microsoft/token",
                "revoke_url": "", "api_url": f"{self.url}/graph/v1.0", "upload_url": "",
            },
            "google": {
                "label": "Google Drive", "client_id": GOOGLE_CLIENT, "client_secret": GOOGLE_CLIENTS[GOOGLE_CLIENT],
                "pc_client_id": GOOGLE_PC_CLIENT, "pc_client_secret": GOOGLE_CLIENTS[GOOGLE_PC_CLIENT],
                "scope": "https://www.googleapis.com/auth/drive.file",
                "device_code_url": f"{self.url}/google/device/code", "token_url": f"{self.url}/google/token",
                "revoke_url": f"{self.url}/google/revoke", "api_url": f"{self.url}/drive/v3",
                "upload_url": f"{self.url}/upload/drive/v3",
            },
        }, indent=1))
        return path

    # What a person or a test does

    def approve(self, user_code: str, answer: str = "allow") -> None:
        with self.lock:
            for code in self.codes.values():
                if code.user_code == user_code:
                    code.answer = answer
                    return
        raise KeyError(user_code)

    def pending_codes(self) -> list[str]:
        with self.lock:
            return [code.user_code for code in self.codes.values() if not code.answer]

    def expire_tokens(self) -> None:
        with self.lock:
            self.access = {token: (service, 0, refresh) for token, (service, _, refresh) in self.access.items()}

    def forget_sessions(self) -> None:
        with self.lock:
            self.sessions.clear()

    def files(self, service: str) -> dict[str, bytes]:
        """Name and content of each file of a service."""
        with self.lock:
            return {item.name: item.data for item in self.items.values() if item.service == service and item.mime != FOLDER_TYPE}

    def used_bytes(self, service: str) -> int:
        return sum(len(data) for data in self.files(service).values())

    def take_fault(self, *kinds: str) -> str:
        with self.lock:
            for fault in self.faults:
                if fault in kinds:
                    self.faults.remove(fault)
                    return fault
        return ""

    def new_id(self, prefix: str) -> str:
        return f"{prefix}{next(self._counter)}{secrets.token_hex(4)}"

    # Tokens

    def issue(self, service: str, refresh_token: str = "") -> dict[str, Any]:
        access = self.new_id("at-")
        refresh_token = refresh_token or self.new_id("rt-")
        with self.lock:
            self.refresh[refresh_token] = service
            self.access[access] = (service, time.time() + self.token_lifetime_s, refresh_token)
        return {"access_token": access, "refresh_token": refresh_token, "expires_in": int(self.token_lifetime_s),
                "token_type": "Bearer"}

    def check_token(self, service: str, header: str) -> bool:
        token = header.removeprefix("Bearer ")
        with self.lock:
            known = self.access.get(token)
        return known is not None and known[0] == service and known[1] > time.time()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Headers and body go out in separate writes; without this, each answer waits for a delayed ACK.
    disable_nagle_algorithm = True

    @property
    def stand_in(self) -> StandIn:
        return self.server.stand_in  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        pass

    # Answers

    def send(self, status: int, body: bytes = b"", kind: str = "application/json", **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, value: Any, status: int = 200, **headers: str) -> None:
        self.send(status, json.dumps(value).encode(), **headers)

    def error(self, status: int, error: str, description: str = "") -> None:
        self.send_json({"error": error, "error_description": description or error}, status)

    def graph_error(self, status: int, code: str) -> None:
        self.send_json({"error": {"code": code, "message": code}}, status)

    # Requests

    def body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def form(self) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(self.body().decode()).items()}

    def do_GET(self) -> None:
        self.route(b"")

    def do_POST(self) -> None:
        self.route(self.body())

    def do_PUT(self) -> None:
        self.route(self.body())

    def do_PATCH(self) -> None:
        self.route(self.body())

    def do_DELETE(self) -> None:
        self.route(b"")

    def route(self, body: bytes) -> None:
        url = urlsplit(self.path)
        path, query = unquote(url.path), {key: values[0] for key, values in parse_qs(url.query).items()}
        stand_in = self.stand_in
        with stand_in.lock:
            stand_in.requests.append((self.command, self.path, dict(self.headers.items()), body))
        if path == "/approve" and self.command == "POST":
            values = {key: values[0] for key, values in parse_qs(body.decode()).items()}
            try:
                stand_in.approve(values.get("user_code", ""), values.get("answer", "allow"))
            except KeyError:
                return self.send(404, b"no such code\n", "text/plain")
            return self.send(200, b"ok\n", "text/plain")
        if path == "/approve":
            return self.send(200, b"Type the code with: curl -d user_code=CODE -d answer=allow THIS-ADDRESS\n", "text/plain")
        fault = stand_in.take_fault("429", "500", "403")
        if fault == "403":  # Google's way of saying the same, without Retry-After.
            return self.send_json({"error": {"code": 403, "errors": [{"reason": "userRateLimitExceeded"}]}}, 403)
        if fault:
            return self.send_json({"error": "throttled"}, int(fault), Retry_After="1")
        form = dict(parse_qs(body.decode(errors="replace"))) if self.headers.get("Content-Type", "").startswith(
            "application/x-www-form") else {}
        values = {key: items[0] for key, items in form.items()}
        if path == "/microsoft/devicecode":
            return self.device_code("onedrive", values)
        if path == "/google/device/code":
            return self.device_code("google", values)
        if path in ("/microsoft/token", "/google/token"):
            return self.token("onedrive" if path.startswith("/microsoft") else "google", values)
        if path == "/google/revoke":
            return self.revoke(values)
        if path.startswith("/upload-session/"):
            return self.session(path.removeprefix("/upload-session/"), body)
        if path.startswith("/download/"):
            return self.download(path.removeprefix("/download/"))
        if path.startswith("/graph/v1.0/"):
            if not stand_in.check_token("onedrive", self.headers.get("Authorization", "")):
                return self.graph_error(401, "InvalidAuthenticationToken")
            return self.graph(path.removeprefix("/graph/v1.0"), body)
        if path.startswith(("/drive/v3/", "/upload/drive/v3/")):
            if not stand_in.check_token("google", self.headers.get("Authorization", "")):
                return self.send_json({"error": {"code": 401, "message": "Invalid Credentials"}}, 401)
            return self.drive(path, query, body)
        self.send(404, b"not found\n", "text/plain")

    # Signing in

    def device_code(self, service: str, values: dict[str, str]) -> None:
        stand_in = self.stand_in
        if not self.is_client(service, values.get("client_id", "")):
            return self.error(400 if service == "onedrive" else 401, "invalid_client")
        scopes = set(values.get("scope", "").split())
        if service == "google" and (not scopes or scopes - GOOGLE_DEVICE_SCOPES):
            return self.error(400, "invalid_scope", "Invalid device flow scope")
        device_code = secrets.token_urlsafe(24)
        user_code = "-".join(secrets.token_hex(2).upper() for _ in range(2))
        with stand_in.lock:
            stand_in.codes[device_code] = Code(service, user_code, time.time() + stand_in.code_lifetime_s, stand_in.interval_s)
        address = "verification_uri" if service == "onedrive" else "verification_url"
        self.send_json({"device_code": device_code, "user_code": user_code, address: f"{stand_in.url}/approve",
                        "expires_in": int(stand_in.code_lifetime_s) or 1, "interval": stand_in.interval_s})

    @staticmethod
    def is_client(service: str, client_id: str) -> bool:
        return client_id in GOOGLE_CLIENTS if service == "google" else client_id == ONEDRIVE_CLIENT

    def token(self, service: str, values: dict[str, str]) -> None:
        stand_in = self.stand_in
        google = service == "google"
        if not self.is_client(service, values.get("client_id", "")):
            return self.error(401 if google else 400, "invalid_client")
        if google and values.get("client_secret") != GOOGLE_CLIENTS[values["client_id"]]:
            return self.error(401, "invalid_client", "The client secret is missing or wrong.")
        grant = values.get("grant_type")
        if grant == "refresh_token":
            refresh_token = values.get("refresh_token", "")
            with stand_in.lock:
                known = stand_in.refresh.get(refresh_token)
                if known == service and not google:
                    del stand_in.refresh[refresh_token]  # Microsoft hands out a new one each time.
            if known != service:
                return self.error(400, "invalid_grant", "The refresh token is not valid.")
            answer = stand_in.issue(service, refresh_token if google else "")
            if google:
                del answer["refresh_token"]
            return self.send_json(answer)
        if grant != "urn:ietf:params:oauth:grant-type:device_code":
            return self.error(400, "unsupported_grant_type")
        with stand_in.lock:
            code = stand_in.codes.get(values.get("device_code", ""))
            if code is None or code.service != service:
                return self.error(400, "invalid_grant")
            now = time.time()
            too_soon = now - code.last_poll < code.interval_s * 0.9
            code.last_poll = now
            if now > code.expires_at:
                return self.error(400, "expired_token")
            if code.answer == "deny":
                return self.error(403 if google else 400, "access_denied" if google else "authorization_declined")
            if too_soon:
                code.interval_s += 5 if code.interval_s >= 1 else 0.2
                return self.error(403 if google else 400, "slow_down")
            if not code.answer:
                return self.error(428 if google else 400, "authorization_pending")
            del stand_in.codes[values["device_code"]]
        self.send_json(stand_in.issue(service))

    def revoke(self, values: dict[str, str]) -> None:
        stand_in = self.stand_in
        token = values.get("token", "")
        with stand_in.lock:
            if token not in stand_in.refresh:
                return self.error(400, "invalid_token")
            del stand_in.refresh[token]
            stand_in.access = {key: value for key, value in stand_in.access.items() if value[2] != token}
            stand_in.revoked.append(token)
        self.send(200, b"")

    # Files

    def download(self, item_id: str) -> None:
        item = self.stand_in.items.get(item_id)
        if item is None:
            return self.send(404, b"")
        self.send_range(item.data)

    def send_range(self, data: bytes) -> None:
        wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if not wanted:
            return self.send(200, data, "application/octet-stream")
        start, end = int(wanted[1]), int(wanted[2]) if wanted[2] else len(data) - 1
        if start >= len(data):
            return self.send(416, b"", Content_Range=f"bytes */{len(data)}")
        end = min(end, len(data) - 1)
        self.send(206, data[start:end + 1], "application/octet-stream", Content_Range=f"bytes {start}-{end}/{len(data)}")

    def find_path(self, name: str) -> Item | None:
        return next((item for item in self.stand_in.items.values() if item.service == "onedrive" and item.name == name), None)

    def graph(self, path: str, body: bytes) -> None:
        stand_in = self.stand_in
        item_path = re.fullmatch(r"/me/drive/special/approot:/(.+?):(/content|/createUploadSession)?", path)
        item_id = re.fullmatch(r"/me/drive/items/([^/]+)(/content)?", path)
        if path == "/me/drive":
            used = stand_in.used_bytes("onedrive")
            return self.send_json({"owner": {"user": {"displayName": "Ann Example"}},
                                   "quota": {"total": stand_in.quota_bytes, "used": used, "remaining": stand_in.quota_bytes - used}})
        if item_path and item_path[2] == "/createUploadSession" and self.command == "POST":
            session_id = stand_in.new_id("s-")
            with stand_in.lock:
                stand_in.sessions[session_id] = Session("onedrive", -1, item_path[1])
            return self.send_json({"uploadUrl": f"{stand_in.url}/upload-session/{session_id}",
                                   "expirationDateTime": "2099-01-01T00:00:00Z", "nextExpectedRanges": ["0-"]})
        item = self.find_path(item_path[1]) if item_path else stand_in.items.get(item_id[1]) if item_id else None
        if (item_path or item_id) and item is None:
            return self.graph_error(404, "itemNotFound")
        if item and (item_path and item_path[2] == "/content" or item_id and item_id[2]) and self.command == "GET":
            return self.send(302, b"", Location=f"{stand_in.url}/download/{item.id}")
        if item and self.command == "GET":
            return self.send_json({"id": item.id, "name": item.name, "size": len(item.data)})
        if item and self.command == "DELETE":
            with stand_in.lock:
                del stand_in.items[item.id]
            return self.send(204)
        self.graph_error(400, "invalidRequest")

    def visible(self, item: Item) -> bool:
        return item.service == "google"

    def drive(self, path: str, query: dict[str, str], body: bytes) -> None:
        stand_in = self.stand_in
        file_id = re.fullmatch(r"/drive/v3/files/([^/]+)", path)
        if path == "/drive/v3/about":
            used = stand_in.used_bytes("google")
            return self.send_json({"user": {"displayName": "Ann Example", "emailAddress": "ann@example.com"},
                                   "storageQuota": {"limit": str(stand_in.quota_bytes), "usage": str(used)}})
        if path == "/drive/v3/files" and self.command == "GET":
            return self.send_json({"files": [{"id": item.id} for item in self.search(query.get("q", ""))]})
        if path == "/drive/v3/files" and self.command == "POST":
            metadata = json.loads(body or b"{}")
            item = Item(stand_in.new_id("g-"), "google", metadata["name"], parent=(metadata.get("parents") or ["root"])[0],
                        mime=metadata.get("mimeType", ""), properties=metadata.get("appProperties", {}), modified=time.time())
            with stand_in.lock:
                stand_in.items[item.id] = item
            return self.send_json({"id": item.id})
        if path in ("/upload/drive/v3/files", "/upload/drive/v3/files/") or path.startswith("/upload/drive/v3/files/"):
            return self.start_google_upload(path.removeprefix("/upload/drive/v3/files").strip("/"), query, body)
        if file_id:
            item = stand_in.items.get(file_id[1])
            if item is None or item.service != "google":
                return self.send_json({"error": {"code": 404, "message": "File not found"}}, 404)
            if self.command == "DELETE":
                with stand_in.lock:
                    del stand_in.items[item.id]
                return self.send(204)
            if query.get("alt") == "media":
                return self.send_range(item.data)
            return self.send_json({"id": item.id, "size": str(len(item.data)), "trashed": False})
        self.send_json({"error": {"code": 400, "message": "bad request"}}, 400)

    def search(self, q: str) -> list[Item]:
        found = [item for item in self.stand_in.items.values() if self.visible(item)]
        if name := re.search(r"name = '([^']*)'", q):
            found = [item for item in found if item.name == name[1]]
        if mime := re.search(r"mimeType = '([^']*)'", q):
            found = [item for item in found if item.mime == mime[1]]
        if parent := re.search(r"'([^']*)' in parents", q):
            found = [item for item in found if item.parent == parent[1]]
        if prop := re.search(r"appProperties has \{ key='([^']*)' and value='([^']*)' \}", q):
            found = [item for item in found if item.properties.get(prop[1]) == prop[2]]
        return sorted(found, key=lambda item: -item.modified)

    def start_google_upload(self, file_id: str, query: dict[str, str], body: bytes) -> None:
        stand_in = self.stand_in
        if query.get("uploadType") != "resumable":
            return self.send_json({"error": {"code": 400, "message": "only resumable"}}, 400)
        metadata = json.loads(body or b"{}")
        size = int(self.headers.get("X-Upload-Content-Length", "-1"))
        if file_id and file_id not in stand_in.items:
            return self.send_json({"error": {"code": 404, "message": "File not found"}}, 404)
        session_id = stand_in.new_id("s-")
        with stand_in.lock:
            stand_in.sessions[session_id] = Session("google", size, metadata.get("name", ""),
                                                    (metadata.get("parents") or ["root"])[0], metadata.get("appProperties", {}), file_id)
        self.send(200, b"", Location=f"{stand_in.url}/upload-session/{session_id}?upload_id={session_id}")

    def session(self, session_id: str, body: bytes) -> None:
        stand_in = self.stand_in
        session = stand_in.sessions.get(session_id)
        google = session is not None and session.service == "google"
        if session is None:
            return self.send_json({"error": {"code": "itemNotFound"}}, 404)
        if not google and self.headers.get("Authorization"):
            return self.graph_error(401, "unauthenticated")  # As OneDrive does with tokens on upload addresses.
        if google and not stand_in.check_token("google", self.headers.get("Authorization", "")):
            return self.send_json({"error": {"code": 401}}, 401)
        if self.command == "GET" and not google:
            return self.send_json({"nextExpectedRanges": [f"{len(session.data)}-"], "expirationDateTime": "2099-01-01T00:00:00Z"})
        if self.command == "DELETE":
            with stand_in.lock:
                del stand_in.sessions[session_id]
            return self.send(204)
        content_range = self.headers.get("Content-Range", "")
        status = re.fullmatch(r"bytes \*/(\d+)", content_range)
        if status and google:
            return self.google_progress(session)
        chunk = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
        if not chunk or int(chunk[2]) - int(chunk[1]) + 1 != len(body):
            return self.send_json({"error": {"code": "invalidRange"}}, 400)
        start, size = int(chunk[1]), int(chunk[3])
        if session.size < 0:
            session.size = size
        if size != session.size or start != len(session.data):
            return self.send_json({"error": {"code": "invalidRange", "expected": len(session.data)}}, 416 if not google else 400)
        is_last = start + len(body) == size
        if not is_last and len(body) % (GOOGLE_UNIT if google else ONEDRIVE_UNIT):
            return self.send_json({"error": {"code": "invalidRange", "message": "chunk size"}}, 400)
        if stand_in.take_fault("drop"):
            # The connection breaks after half of the chunk arrived.
            with stand_in.lock:
                session.data += body[:len(body) // 2]
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        with stand_in.lock:
            session.data += body
        if stand_in.on_chunk:
            stand_in.on_chunk(len(session.data))
        if not is_last:
            if google:
                return self.google_progress(session)
            return self.send_json({"nextExpectedRanges": [f"{len(session.data)}-"]}, 202)
        if stand_in.used_bytes(session.service) + size > stand_in.quota_bytes:
            return (self.send_json({"error": {"code": 403, "errors": [{"reason": "storageQuotaExceeded"}]}}, 403) if google
                    else self.graph_error(507, "quotaLimitReached"))
        with stand_in.lock:
            del stand_in.sessions[session_id]
            if google:
                item = stand_in.items.get(session.file_id) or Item(
                    stand_in.new_id("g-"), "google", session.name, parent=session.parent, properties=session.properties)
            else:
                item = self.find_path(session.name) or Item(stand_in.new_id("m-"), "onedrive", session.name)
            item.data, item.modified = bytes(session.data), time.time()
            stand_in.items[item.id] = item
        self.send_json({"id": item.id, "name": item.name, "size": len(item.data)}, 201)

    def google_progress(self, session: Session) -> None:
        if session.data:
            return self.send(308, b"", Range=f"bytes=0-{len(session.data) - 1}")
        self.send(308, b"")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--apps", type=Path, required=True, help="where to write the apps file")
    parser.add_argument("--quota-gb", type=float, default=15)
    arguments = parser.parse_args()
    stand_in = StandIn(arguments.port)
    stand_in.quota_bytes = int(arguments.quota_gb * 10 ** 9)
    stand_in.interval_s = 2
    stand_in.write_apps(arguments.apps)
    print(f"Stand-in at {stand_in.url}; apps file {arguments.apps}", flush=True)
    stand_in.server.serve_forever()


if __name__ == "__main__":
    main()
