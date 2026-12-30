# Apps

Programs that start straight from the boot menu, with no operating system: Doom, a Game Boy, and
games of Boot-Anything's own. Each is one UEFI program for x86-64 (`NAME.efi`). iPXE starts it with
`chain`, and the menu comes back when it ends. The same file also starts from a USB stick.
[docs/apps.md](../docs/apps.md) is for the people who play them.

```bash
apps/build.sh                    # every app, into apps/build/NAME.efi
apps/build.sh doom gameboy       # only these
python3 apps/platform/fetch_files.py /tmp/files doom gameboy   # their game files, checked
```

`build.sh` needs `python3`, `make`, `curl`, `patch` and a compiler for x86-64: `gcc` on an x86-64
Linux, `gcc-x86-64-linux-gnu` on an Arm Linux, `brew install x86_64-elf-gcc` on a Mac.

## Layout

| Path | What it is |
|---|---|
| `platform/platform.h` | Everything an app gets: screen, keys, time, memory, files. The contract between the apps and the platform |
| `platform/efi_*.c`, `efi.h` | The platform on UEFI: Graphics Output, Simple Text Input Ex, the TSC clock, files |
| `platform/keys.c` | Makes up key releases from the firmware's key repeats; runs anywhere, for tests |
| `platform/libc/` | A small C library for ported code: strings, `printf`, `sscanf`, read-only `fopen`, `setjmp` |
| `platform/app.ld`, `app.mk`, `elf2efi.py` | Building: a position-independent ELF file, turned into PE32+ with base relocations |
| `platform/fetch_files.py` | Downloads the files listed in `APP/files.json` and checks their SHA-256 |
| `doom/` | [doomgeneric](https://github.com/ozkl/doomgeneric) (GPL-2.0), fetched at a fixed commit and changed by `doom.patch` |
| `gameboy/` | A game list and the [Peanut-GB](https://github.com/deltabeard/Peanut-GB) emulator (MIT), fetched at a fixed commit |
| `common/` | Drawing and fonts shared by Boot-Anything's own games |

## Add an app

1. Make a folder with C files, one of which defines `void app_main(void)`. Include `platform.h`.
2. Run `apps/build.sh NAME`. It builds `NAME/*.c` and `common/*.c` with the platform.
3. Try it without a network: copy `build/NAME.efi` to `EFI/BOOT/BOOTX64.EFI` on a FAT stick, or
   in QEMU with `-drive file=fat:rw:FOLDER,format=raw,if=none,id=s -device usb-storage,drive=s`
   and OVMF.

An `app.conf` in the folder, read by `build.sh` with bash, can set `SOURCES` and `APP_CFLAGS`, and
fetch code with `fetch_source NAME URL SHA256 [PATCH]` (see `doom/app.conf`). Files that the app
needs at run time go in `files.json`.

## How the platform works

- **Starting and ending.** `efi_main` turns off the firmware's five-minute watchdog, measures the
  processor's time stamp counter against the firmware's delay, and calls `app_main`. Ending, also
  from `exit()` or `platform_fail()`, frees all memory and returns to iPXE with `Exit()`.
  UEFI requires SSE to be on; it is turned on only if a program before switched it off.
- **Screen.** The app draws `0x00RRGGBB` pixels at its own size. They are scaled by whole numbers
  into a back buffer and copied to the screen with one `Blt`, which takes that pixel layout on
  every screen, including ones without a frame buffer. The current mode is kept when the picture
  fits.
- **Keys.** UEFI reports key presses, not releases. A key counts as held for 600 ms after a press,
  and, once it repeats, until its repeats stop. Shift, Ctrl and Alt get real releases where the
  firmware reports them, which most does. Keyboards repeat only the last key, so two ordinary keys
  cannot be held together; a modifier and a key can.
- **Files.** `platform_file()` reads from the folder the app was loaded from. On a stick that is
  its folder; under iPXE it is iPXE's own file system, which holds every file the script fetched
  with `imgfetch --name NAME`. Both are read-only.
