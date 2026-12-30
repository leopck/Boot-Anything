"""One web server for two audiences: the setup website, and the computers that boot.

    /            the website; everything it does needs the key from the setup link
    /api/...     what the website calls
    /boot/...    read-only files for booting computers, which cannot sign in
    /remote/...  the same for computers elsewhere, behind a link from remote.py; the only part that a
                 proxy may bring in from the internet
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import re
import shutil
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import media, remote
from .app import BOOT_FILES, BootAnything
from .catalog import BY_ID, Kind
from .downloads import WINDOWS
from .settings import SettingsError

log = logging.getLogger(__name__)

WEB_FILES = Path(__file__).with_name("web")
COOKIE = "boot_anything_key"
COOKIE_AGE_S = 365 * 24 * 3600
MAX_BODY_BYTES = 100_000
# Small container images have no list of file types.
mimetypes.add_type("font/ttf", ".ttf")
FROM_COMPUTER = re.compile(r"/boot/from/([0-9a-f]{2}(?:-[0-9a-f]{2}){5})/(.+)")
MAC = r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}"
HOST = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?|\[[0-9a-fA-F:.]{2,45}\](:[0-9]{1,5})?")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # A browser asks for every icon at once. The default of 5 waiting connections drops some.
    request_queue_size = 128

    def __init__(self, bootanything: BootAnything) -> None:
        super().__init__(("", bootanything.port), Handler)
        self.bootanything = bootanything


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "Boot-Anything"
    sys_version = ""
    timeout = 120

    @property
    def bootanything(self) -> BootAnything:
        return self.server.bootanything

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("%s %s", self.address_string(), remote.redact(format % args))

    # Answers

    def _send(self, body: bytes, kind: str, status: HTTPStatus = HTTPStatus.OK, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_text(self, text: str | None) -> None:
        if text is None:
            return self._send_error(HTTPStatus.NOT_FOUND)
        self._send(text.encode(), "text/plain; charset=utf-8")

    def _send_json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(json.dumps(value).encode(), "application/json", status)

    def _send_error(self, status: HTTPStatus) -> None:
        self._send(f"{status.phrase}\n".encode(), "text/plain; charset=utf-8", status)

    def _send_file(self, folder: Path, name: str, suffix: bytes = b"") -> None:
        """Send a file from inside `folder`, and nothing outside it, followed by `suffix`."""
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return self._send_error(HTTPStatus.NOT_FOUND)
        with path.open("rb") as file:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(path.stat().st_size + len(suffix)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(file, self.wfile, 1 << 20)
                self.wfile.write(suffix)

    def _send_stick(self, link_id: str | None) -> None:
        try:
            servers, name = self.bootanything.stick(link_id)
        except remote.RemoteError as error:
            return self._send_json({"field": "remote", "error": str(error)}, HTTPStatus.BAD_REQUEST)
        files = media.stick_files(BOOT_FILES / "ipxe.efi", media.render_autoexec(servers, name))
        file_name = f"boot-anything-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}.img"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(media.image_size(files)))
        self.send_header("Content-Disposition", f'attachment; filename="{file_name}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            media.write_image(self.wfile, files)

    # Who asks

    def _is_key(self, value: str) -> bool:
        return hmac.compare_digest(value.encode(), self.bootanything.key.encode())

    def _is_signed_in(self) -> bool:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return False
        return cookie is not None and self._is_key(unquote(cookie.value))

    def _is_same_site(self) -> bool:
        """The request comes from this website, not from another one open in the same browser."""
        origin = self.headers.get("Origin")
        return origin is None or urlsplit(origin).netloc == self.headers.get("Host")

    # Requests

    def do_GET(self) -> None:
        try:
            self._get()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass  # The computer restarted or stopped loading.

    do_HEAD = do_GET

    def _get(self) -> None:
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path.startswith(remote.PREFIX):
            request = self.bootanything.remote.open(path)
            if request is None:
                return self._send_error(HTTPStatus.NOT_FOUND)
            return self._get_boot_file(request.boot_path, parse_qs(url.query), request)
        if remote.is_forwarded(self.headers):
            # A proxy that forwards more than /remote/ would put the boot files on the internet.
            return self._send_error(HTTPStatus.FORBIDDEN)
        if path.startswith("/boot/"):
            return self._get_boot_file(path, parse_qs(url.query))
        if path == "/health":
            return self._send_text("ok\n")
        if path == "/":
            key = parse_qs(url.query).get("key", [""])[0]
            if key and self._is_key(key):
                # Keep the key out of the address bar and the browser's history.
                cookie = f"{COOKIE}={quote(key)}; Path=/; Max-Age={COOKIE_AGE_S}; HttpOnly; SameSite=Strict"
                return self._send(b"", "text/plain", HTTPStatus.SEE_OTHER, Location="/", Set_Cookie=cookie)
            return self._send_file(WEB_FILES, "index.html" if self._is_signed_in() else "locked.html")
        if path == "/api/state":
            if not self._is_signed_in():
                return self._send_error(HTTPStatus.UNAUTHORIZED)
            return self._send_json(self.bootanything.state())
        stick = re.fullmatch(r"/api/(?:remote/([0-9a-f]+)/)?stick\.img", path)
        if stick:
            if not self._is_signed_in():
                return self._send_error(HTTPStatus.UNAUTHORIZED)
            return self._send_stick(stick[1])
        self._send_file(WEB_FILES, path.lstrip("/"))

    def _get_boot_file(self, path: str, query: dict[str, list[str]],
                       remote_request: remote.RemoteRequest | None = None) -> None:
        """A file for a computer that boots, here or, with `remote_request`, elsewhere."""
        address = self.client_address[0]
        if remote_request:
            address = remote.client_address(self.headers, address)
        if path == "/boot/menu.png":
            return self._send_file(BOOT_FILES, "menu.png")
        if picture := re.fullmatch(r"/boot/pictures/([a-z0-9-]+\.png)", path):
            return self._send_file(BOOT_FILES / "pictures", picture[1])
        if remote_request and path == "/boot/ipxe.efi":
            return self._send_file(BOOT_FILES, "ipxe.efi")
        if remote_request and path == "/boot/autoexec.ipxe":
            return self._send_text(self.bootanything.remote.render_autoexec(remote_request.link))
        if not remote_request and path.startswith("/boot/signed/"):
            return self._send_file(self.bootanything.signed_boot.folder, path.removeprefix("/boot/signed/"))
        if not remote_request and path == "/boot/wifi.json":
            return self._send_text(self.bootanything.wifi_menu())
        if not remote_request and path == "/boot/boot-anything-wifi.efi":
            return self._send_file(self.bootanything.signed_boot.wifi_file.parent, self.bootanything.signed_boot.wifi_file.name)
        match = FROM_COMPUTER.fullmatch(path)
        if not match:
            return self._send_error(HTTPStatus.NOT_FOUND)
        mac, rest = match[1].replace("-", ":"), match[2]
        folder, _, name = rest.partition("/")
        computers = self.bootanything.computers
        if rest == "report":
            computers.report(mac, address, {key: values[0] for key, values in query.items()})
            return self._send_text("ok\n")
        if rest == "started":
            computers.start_elsewhere(mac, address, query.get("name", ["Another system"])[0])
            return self._send_text("ok\n")
        if rest == "menu.ipxe":
            return self._send_text(self.bootanything.remote_menu(mac) if remote_request else self.bootanything.menu(mac))
        if folder == "images":
            image_id, _, file = name.partition("/")
            if file == "start.ipxe":
                return self._send_text(self.bootanything.start_image(image_id, mac, address))
            return self._send_text(self.bootanything.preparation_file(file, mac))
        if folder == "apps" and (system := BY_ID.get(name.removesuffix(".efi"))) and system.kind is Kind.APP:
            computers.start_elsewhere(mac, address, system.label)
            return self._send_file(self.bootanything.signed_boot.find_app(name), name)
        if folder == "games":
            return self._send_file(self.bootanything.games_folder, name)
        if folder == "autoinstall":
            if name == "status":
                self.bootanything.autoinstalls.report_status(
                    mac, query.get("state", [""])[0], query.get("reason", [""])[0])
                return self._send_text("ok\n")
            return self._send_text(self.bootanything.autoinstalls.answer_file(mac, name, self._boot_base()))
        if folder == "seed":
            if name == "user-data":
                computers.request_seed(mac, address)
            return self._send_text(self.bootanything.seed(name))
        if folder == "windows":
            return self._send_text(self.bootanything.file_share.render(name))
        if folder == "systems":
            system_id, _, file = name.partition("/")
            if system_id not in BY_ID:
                return self._send_error(HTTPStatus.NOT_FOUND)
            computers.request_file(mac, address, system_id, file)
            folder = self.bootanything.systems_folder / system_id
            suffix = b""
            if remote_request and (folder / file).is_file():
                suffix = remote.initrd_suffix(system_id, file, (folder / file).stat().st_size,
                                              remote.find_ca_bundle().read_bytes())
            return self._send_file(folder, file, suffix)
        self._send_error(HTTPStatus.NOT_FOUND)

    def _boot_base(self) -> str:
        """This server's /boot address as the computer reached it, which its installer can reach as well."""
        host = self.headers.get("Host", "")
        return f"http://{host}/boot" if HOST.fullmatch(host) else f"http://{self.server.server_address[0]}/boot"

    def _post_hardware(self, mac: str) -> None:
        """The hardware report from the menu, which cannot sign in like the website."""
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            return self._send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if not self.bootanything.record_hardware(mac, self.client_address[0], self.rfile.read(length)):
            return self._send_error(HTTPStatus.BAD_REQUEST)
        self._send_text("ok\n")

    def do_POST(self) -> None:
        if remote.is_forwarded(self.headers):
            return self._send_error(HTTPStatus.FORBIDDEN)
        computer = FROM_COMPUTER.fullmatch(urlsplit(self.path).path)
        if computer and computer[2] == "hardware":
            return self._post_hardware(computer[1].replace("-", ":"))
        if not self._is_signed_in() or not self._is_same_site():
            return self._send_error(HTTPStatus.UNAUTHORIZED)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            return self._send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            values = json.loads(self.rfile.read(length) or "{}")
            self._act(urlsplit(self.path).path, values)
        except SettingsError as error:
            self._send_json({"field": error.field, "error": str(error)}, HTTPStatus.BAD_REQUEST)
        except remote.RemoteError as error:
            self._send_json({"field": "remote", "error": str(error)}, HTTPStatus.BAD_REQUEST)
        except json.JSONDecodeError:
            self._send_error(HTTPStatus.BAD_REQUEST)

    def _act(self, path: str, values: dict[str, Any]) -> None:
        library = self.bootanything.library
        actions = {"download": library.request, "cancel": library.cancel, "remove": library.remove}
        match = re.fullmatch(r"/api/systems/([a-z-]+)/(download|cancel|remove)", path)
        image = re.fullmatch(r"/api/images(?:/([0-9a-f]+)/(change|save|discard|back|remove))?", path)
        computer = re.fullmatch(f"/api/computers/({MAC})/(wake|start-once|cancel-start|reset-install)", path)
        rule = re.fullmatch(r"/api/autoinstall/rules(?:/([0-9a-f]+)/(enable|disable|move|remove))?", path)
        removed_link = re.fullmatch(r"/api/remote/links/([0-9a-f]+)/remove", path)
        if path == "/api/settings":
            self.bootanything.change_settings(values)
        elif path == "/api/windows":
            self.bootanything.add_windows(str(values.get("link") or ""), str(values.get("file") or ""))
        elif image:
            self.bootanything.change_image(image[2] or "create", image[1] or "", values)
        elif computer and computer[2] == "wake":
            self.bootanything.wake(computer[1])
        elif computer and computer[2] == "start-once":
            self.bootanything.start_once(computer[1], values)
        elif computer and computer[2] == "cancel-start":
            self.bootanything.one_time_starts.cancel(computer[1])
        elif computer and computer[2] == "reset-install":
            self.bootanything.autoinstalls.reset(computer[1])
        elif rule:
            self.bootanything.change_autoinstall(rule[2] or "save", rule[1] or "", values)
        elif path == "/api/secure-boot/key":
            self.bootanything.create_signing_key()
        elif path == "/api/remote/address":
            self.bootanything.remote.set_address(values.get("address"))
        elif path == "/api/remote/links":
            self.bootanything.remote.create(values.get("name"))
        elif removed_link:
            self.bootanything.remote.remove(removed_link[1])
        elif path == "/api/network/accept":
            self.bootanything.accept_network()
        elif path == "/api/pause":
            self.bootanything.pause(bool(values.get("paused")))
        elif match and match[1] in BY_ID and BY_ID[match[1]].is_downloaded and match.groups() != (WINDOWS, "download"):
            actions[match[2]](match[1])
        else:
            return self._send_error(HTTPStatus.NOT_FOUND)
        self._send_json(self.bootanything.state())
