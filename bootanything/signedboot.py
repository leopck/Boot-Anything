"""Keep the files for computers with Secure Boot on: iPXE's signed chain and, with a key, signed copies of our own."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from . import secureboot
from .downloads import DownloadError
from .secureboot import SecureBootError, SigningKey

log = logging.getLogger(__name__)


class SignedBoot:
    def __init__(self, tftp_folder: Path, data_folder: Path, boot_files: Path) -> None:
        self.folder = tftp_folder / secureboot.SIGNED_FOLDER
        self.problem = ""
        self._cache = data_folder / "cache"
        self._key_folder = data_folder / "key"
        self._boot_files = boot_files
        self._fetching: threading.Thread | None = None

    @property
    def is_ready(self) -> bool:
        return secureboot.has_signed_files(self.folder)

    @property
    def key(self) -> SigningKey | None:
        return secureboot.find_key(self._key_folder)

    def fetch(self) -> None:
        """Download the signed files in the background, unless that is happening already."""
        if self._fetching and self._fetching.is_alive():
            return
        self._fetching = threading.Thread(target=self._fetch, name="secure-boot", daemon=True)
        self._fetching.start()

    def _fetch(self) -> None:
        try:
            secureboot.fetch_signed_files(self.folder, self._cache)
            self.problem = ""
        except (DownloadError, OSError, KeyError, ValueError) as error:
            log.warning("Secure Boot: %s", error)
            self.problem = f"The signed files could not be downloaded: {error}"

    def write_scripts(self, base: str) -> None:
        """What the signed iPXE runs, for this address of the server."""
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "autoexec.ipxe").write_text(secureboot.render_signed_autoexec(base, self.key is not None))
        (self.folder / secureboot.CHAINED_SCRIPT).write_text(secureboot.render_chained_autoexec(base))
        if key := self.key:
            self._sign_own_programs(key)

    def create_key(self) -> None:
        self._sign_own_programs(secureboot.create_key(self._key_folder))

    def _sign_own_programs(self, key: SigningKey) -> None:
        """Signed copies of Boot-Anything's iPXE and apps. They start without Secure Boot as well."""
        try:
            secureboot.install_own_ipxe(self._boot_files / "snponly.efi", self.folder, key)
            (self.folder / "apps").mkdir(parents=True, exist_ok=True)
            for app in (self._boot_files / "apps").glob("*.efi"):
                secureboot.sign_file(app, self.folder / "apps" / app.name, key)
        except (SecureBootError, OSError) as error:
            log.warning("Secure Boot: %s", error)
            self.problem = f"Boot-Anything's own programs could not be signed: {error}"

    def sign_linux(self, program: Path) -> Path | None:
        """A copy of Boot-Anything Linux signed with this server's key, or None without a key."""
        key = self.key
        if key is None:
            return None
        self._cache.mkdir(parents=True, exist_ok=True)
        signed = self._cache / program.name
        secureboot.sign_file(program, signed, key)
        return signed

    def find_app(self, name: str) -> Path:
        """The folder with this app, signed if there is a key."""
        signed = self.folder / "apps"
        return signed if self.key and (signed / name).is_file() else self._boot_files / "apps"

    def state(self) -> dict[str, object]:
        return {"is_ready": self.is_ready, "has_key": self.key is not None, "problem": self.problem}
