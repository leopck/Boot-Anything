#!/usr/bin/env python3
"""Join the files of linux/build.py and linux/browser.py into an image to write to a USB stick.

    linux/stick.py          out/boot-anything-stick.img, from the three files in out/

The website makes the same stick, with the address of its server in the settings file.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from bootanything import media  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, default=HERE / "out", help="where the files are (default: %(default)s)")
    parser.add_argument("--output", type=Path, default=HERE / "out" / "boot-anything-stick.img")
    arguments = parser.parse_args()
    try:
        files = media.linux_stick_files(arguments.folder, media.render_linux_settings())
    except media.MediaError:
        parser.error(f"Build {media.LINUX_LOADER}, {' and '.join(media.LINUX_IMAGES)} in {arguments.folder} first.")
    with arguments.output.open("wb") as output:
        media.write_image(output, files)
    print(f"{arguments.output}: {arguments.output.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
