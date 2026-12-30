"""Download the files that apps need, such as Doom's game data, and check them against their checksums.

    python3 fetch_files.py FOLDER APP...     for example: fetch_files.py /tmp/files doom gameboy

Each app lists its files in apps/APP/files.json. They land in FOLDER/APP/, ready to copy next to
APP.efi on a USB stick, or for a server to offer.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

APPS = Path(__file__).resolve().parent.parent
USER_AGENT = "Boot-Anything (+https://github.com/leopck/Boot-Anything)"
TIMEOUT_S = 60
CHUNK_BYTES = 1 << 20


class FetchError(Exception):
    """A file that cannot be used; the message says what to do."""


@dataclass(frozen=True)
class AppFile:
    name: str
    """What the app looks for."""
    url: str
    sha256: str
    """Of what the URL returns."""
    member: str | None = None
    """The file inside the zip archive at the URL, if it is one."""


def load_manifest(path: Path) -> list[AppFile]:
    files = []
    for entry in json.loads(path.read_text())["files"]:
        name = entry["name"]
        if Path(name).name != name or name.startswith("."):
            raise FetchError(f"{path}: {name!r} must be a plain file name")
        files.append(AppFile(name, entry["url"], entry["sha256"].lower(), entry.get("member")))
    return files


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path, sha256: str) -> None:
    """Saves the URL as `target`, but only if it matches the checksum."""
    partial = target.with_name(target.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response, partial.open("wb") as file:
        shutil.copyfileobj(response, file, CHUNK_BYTES)
    if _sha256(partial) != sha256:
        partial.unlink()
        raise FetchError(f"{url} does not match its checksum. Try again later; if it keeps failing, "
                         "the project has changed the file and apps/*/files.json needs updating.")
    partial.replace(target)


def fetch(files: list[AppFile], folder: Path) -> None:
    """Puts every file into `folder`. Each URL is downloaded once, even if several files use it."""
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        downloads: dict[str, Path] = {}
        for file in files:
            if file.url not in downloads:
                downloads[file.url] = Path(temporary) / str(len(downloads))
                download(file.url, downloads[file.url], file.sha256)
            source = downloads[file.url]
            partial = folder / (file.name + ".part")
            if file.member is None:
                shutil.copyfile(source, partial)
            else:
                with zipfile.ZipFile(source) as archive:
                    if file.member not in archive.namelist():
                        raise FetchError(f"{file.member} is missing from {file.url}.")
                    with archive.open(file.member) as packed, partial.open("wb") as unpacked:
                        shutil.copyfileobj(packed, unpacked, CHUNK_BYTES)
            partial.replace(folder / file.name)


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__.strip().splitlines()[2].strip())
    target = Path(sys.argv[1])
    try:
        for app in sys.argv[2:]:
            manifest = APPS / app / "files.json"
            if not manifest.exists():
                raise FetchError(f"{app} needs no files, or there is no app called {app}.")
            fetch(load_manifest(manifest), target / app)
            print(f"{target / app}: ready")
    except (FetchError, OSError) as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
