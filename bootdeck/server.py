"""One web server for two audiences: the setup website, and the computers that boot.

    /            the website; everything it does needs the key from the setup link
    /api/...     what the website calls
    /boot/...    read-only files for booting computers, which cannot sign in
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

from .app import BOOT_FILES, BootDeck
from .catalog import BY_ID
from .downloads import WINDOWS
from .settings import SettingsError

log = logging.getLogger(__name__)

WEB_FILES = Path(__file__).with_name("web")
COOKIE = "bootdeck_key"
COOKIE_AGE_S = 365 * 24 * 3600
MAX_BODY_BYTES = 100_000
# Small container images have no list of file types.
mimetypes.add_type("font/ttf", ".ttf")
FROM_COMPUTER = re.compile(r"/boot/from/([0-9a-f]{2}(?:-[0-9a-f]{2}){5})/(.+)")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # A browser asks for every icon at once. The default of 5 waiting connections drops some.
    request_queue_size = 128

    def __init__(self, bootdeck: BootDeck) -> None:
        super().__init__(("", bootdeck.port), Handler)
        self.bootdeck = bootdeck


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "BootDeck"
    sys_version = ""
    timeout = 120

    @property
    def bootdeck(self) -> BootDeck:
        return self.server.bootdeck

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("%s %s", self.address_string(), format % args)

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

    def _send_file(self, folder: Path, name: str) -> None:
        """Send a file from inside `folder`, and nothing outside it."""
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return self._send_error(HTTPStatus.NOT_FOUND)
        with path.open("rb") as file:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(file, self.wfile, 1 << 20)

    # Who asks

    def _is_key(self, value: str) -> bool:
        return hmac.compare_digest(value.encode(), self.bootdeck.key.encode())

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
            return self._send_json(self.bootdeck.state())
        self._send_file(WEB_FILES, path.lstrip("/"))

    def _get_boot_file(self, path: str, query: dict[str, list[str]]) -> None:
        address = self.client_address[0]
        if path == "/boot/menu.ipxe":
            return self._send_text(self.bootdeck.menu())
        if path == "/boot/menu.png":
            return self._send_file(BOOT_FILES, "menu.png")
        match = FROM_COMPUTER.fullmatch(path)
        if not match:
            return self._send_error(HTTPStatus.NOT_FOUND)
        mac, rest = match[1].replace("-", ":"), match[2]
        folder, _, name = rest.partition("/")
        computers = self.bootdeck.computers
        if rest == "report":
            computers.report(mac, address, {key: values[0] for key, values in query.items()})
            return self._send_text("ok\n")
        if rest == "started":
            computers.start_elsewhere(mac, address, query.get("name", ["Another system"])[0])
            return self._send_text("ok\n")
        if folder == "seed":
            if name == "user-data":
                computers.request_seed(mac, address)
            return self._send_text(self.bootdeck.seed(name))
        if folder == "windows":
            return self._send_text(self.bootdeck.file_share.render(name))
        if folder == "systems":
            system_id, _, file = name.partition("/")
            if system_id not in BY_ID:
                return self._send_error(HTTPStatus.NOT_FOUND)
            computers.request_file(mac, address, system_id, file)
            return self._send_file(self.bootdeck.systems_folder / system_id, file)
        self._send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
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
        except json.JSONDecodeError:
            self._send_error(HTTPStatus.BAD_REQUEST)

    def _act(self, path: str, values: dict[str, Any]) -> None:
        library = self.bootdeck.library
        actions = {"download": library.request, "cancel": library.cancel, "remove": library.remove}
        match = re.fullmatch(r"/api/systems/([a-z-]+)/(download|cancel|remove)", path)
        if path == "/api/settings":
            self.bootdeck.change_settings(values)
        elif path == "/api/windows":
            self.bootdeck.add_windows(str(values.get("link") or ""), str(values.get("file") or ""))
        elif path == "/api/network/accept":
            self.bootdeck.accept_network()
        elif path == "/api/pause":
            self.bootdeck.pause(bool(values.get("paused")))
        elif match and match[1] in BY_ID and BY_ID[match[1]].is_downloaded and match.groups() != (WINDOWS, "download"):
            actions[match[2]](match[1])
        else:
            return self._send_error(HTTPStatus.NOT_FOUND)
        self._send_json(self.bootdeck.state())
