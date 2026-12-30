# Web browser

![Firefox, started from the stick](images/browser.png)

Boot-Anything Linux can open Firefox on a PC without starting the PC's own system. Choose
**Browse the web** on its home menu, or put `start = browser` in the settings file on the stick, and
Firefox opens full screen, with tabs and an address bar, as a browser normally looks. Close it
with the x at the top right, or with Ctrl+Q, and the home menu comes back.

Nothing is kept. Firefox runs from a read-only image, and everything it writes (history, cookies,
downloads, passwords you type) stays in memory, which is emptied when the browser closes and in
any case when the PC turns off. The PC's own disks are left alone.

## What you need

- `browser.img` next to `boot-anything-linux.efi` on the stick (in `EFI/BOOT/` when the stick
  starts as `EFI/BOOT/BOOTX64.EFI`), or a Boot-Anything server that has the browser, see
  [From the network](#from-the-network).
- A network: a cable, or Wi-Fi with its name and password in the settings file or typed on the
  screen. Without one, Boot-Anything says so and offers to try again.
- 4 GB of memory. Started over the network, the image itself takes 444 MB of it.
- The image belongs to the `.efi` file it was built with. Each `.efi` file knows the checksum of
  its own `browser.img` and refuses any other, so copy both from the same release or build.

## Settings

These lines in `boot-anything-linux.txt` on the stick concern the browser:

```
start = browser                 open the browser straight away, without the home menu
page = https://example.org/     the first page; Firefox's start page without it
keyboard = de                   the keyboard layout; the firmware's language without it
```

`keyboard` takes the names of X keyboard layouts: `us`, `gb`, `de`, `fr`, `ch`, `es`, `it`,
`jp`, and so on. Without it, the layout follows the language that the PC's firmware is set to,
which is often English even on PCs sold elsewhere. Layouts without Latin letters, such as Russian
or Greek, come with the US layout first; Alt+Shift switches between them. Websites are asked for
pages in the firmware's language first, then in English. Firefox's own menus are in English.

## What is in it

- Firefox with its own protection of each website from the others (its sandbox) turned on, as a
  user without rights to the PC. Each website's process runs in a user namespace of its own,
  under a seccomp filter.
- Codecs for video (H.264, VP9, AV1) and sound, played through ALSA.
- Fonts for Latin, Greek, Cyrillic, Chinese, Japanese, Korean, Arabic, Hebrew, Hindi and other
  Devanagari languages, Bengali, Tamil, Thai, Armenian and Georgian, and emoji.
- Graphics drivers for Intel (`i915`, `xe`), AMD (`amdgpu`, and `radeon` for older cards) and NVIDIA
  (`nouveau`), with their firmware. Where none of them fits, the browser draws in software on the
  screen that the firmware set up, which works on every PC that shows Boot-Anything's menu.
- Drivers for keyboards, mice, the touchpads and touch screens of laptops, sound (HD Audio, Intel's
  and AMD's sound processors with SOF firmware) and webcams (`uvcvideo`), as far as Linux 7.3
  supports them.
- The clock: PCs whose clock is wrong would get errors on every secure website. A clock that shows
  a time between the build of Boot-Anything Linux and ten years later is used as it is, and corrected
  from the network (NTP, or a web server's time where NTP is blocked) while the browser runs. Any
  other clock makes the browser wait for the network's time.

Tried so far in a virtual PC only: secure websites in several scripts, the sandbox, the settings
below, the keyboard setting, and closing back to the menu. Real PCs, video, sound, GPUs and webcams
are not tried yet.

Settings are chosen for a browser that forgets: no welcome pages, no telemetry, no studies, no
offer to remember passwords, no Firefox account, and DuckDuckGo as the search engine. A new tab
shows the search box only: no shortcuts, stories, widgets, weather or wallpapers. You can change
all of this in Firefox's settings for the time it runs.

Before you type anything, Firefox contacts only what keeps it safe, as seen in a virtual PC:
Mozilla's remote settings (`firefox.settings.services.mozilla.com` and its two CDN hosts), which
carry the lists of revoked certificates and harmful add-ons, Google's Safe Browsing lists, and
`firefox-portal-detection.com`, which finds out whether a hotel or train Wi-Fi wants you to sign in
first. Boot-Anything itself asks `pool.ntp.org` for the time. Add-on and plug-in updates, web push,
Mozilla's suggestion service and the guess of your country are off.

## Limits

- **Films and series from streaming services** do not play. They need Widevine, which Google
  makes only for other Linux systems, and which Firefox would have to download at every start.
  YouTube and most other video should play, but nobody has tried it on a real PC yet.
- **Sound** should work on PCs with ordinary HD Audio, and on most laptops with Intel's or AMD's sound
  processors (SOF). Some laptops need settings for their speaker amplifiers that only a full
  Linux system with PipeWire applies; they stay silent, and headphones may still work.
- **Saving files**: downloads go to memory and are gone when the browser closes. The browser
  cannot save to a USB stick, because nothing but the browser's own image is mounted.
- **NVIDIA graphics cards** from 2016 onwards draw slowly with `nouveau`; the screen works, but video
  in high resolution may stutter. NVIDIA's own driver may not be passed on.
- **No extensions or bookmarks are kept**: you can add them, and they are gone afterwards.
- **Printing** is not possible.

## From the network

A Boot-Anything server can offer the browser in its network boot menu, as **Web browser** under
Run. A PC with a network cable then starts it without any stick:

1. On Boot-Anything's website, choose **Web browser** and download it. The server fetches
   `boot-anything-linux.efi`, `wifi.img` and `browser.img` from the latest release of Boot-Anything
   on GitHub, checks them against the release's `SHA256SUMS`, and keeps them in
   `data/systems/browser/`.
2. Start the PC from the network and choose **Web browser**.

iPXE loads `boot-anything-linux.efi` and tells it to open the browser and where the server is.
Boot-Anything Linux then downloads `browser.img` from the server into memory, checks it block by
block as it reads it, and starts Firefox.

To offer your own build instead, put your `boot-anything-linux.efi`, `wifi.img` and `browser.img`
into `data/systems/browser/`, and a file `version.txt` with any text, such as `own build`. The
three files must come from the same build. Downloading the browser on the website again replaces
them with the release.

With Secure Boot on, the PC starts only `.efi` files that it trusts; see
[Secure Boot](secure-boot.md).

## How it is made

`browser.img` is a squashfs file system, compressed with zstd, with a dm-verity hash tree after it.
Boot-Anything Linux reads only the blocks that are needed, straight from the stick, and Linux checks
each block against the hash tree as it reads it. The files that starting Firefox opens come first
in the image, in the order it opens them (`linux/browser/start-order.txt`, recorded with
`linux/browser/record-start-order`), and Boot-Anything reads them ahead while the network comes up. The root hash and the size are built into
`boot-anything-linux.efi`, so a changed or swapped image does not start.

| Path | What it does |
|---|---|
| [`linux/browser.py`](../linux/browser.py) | Takes Firefox, cage, Mesa, the fonts, firmware and drivers out of Alpine's packages, and writes `browser.img` |
| [`linux/squashfs.py`](../linux/squashfs.py) | Writes the squashfs file system in Python, so that no `mksquashfs` is needed |
| [`linux/verity.py`](../linux/verity.py) | Adds the dm-verity hash tree |
| [`linux/browser-packages.txt`](../linux/browser-packages.txt) | The packages; `browser-packages.lock` pins them with their checksums |
| [`linux/browser/root/`](../linux/browser/root) | Firefox's settings, the users, and `/sbin/start-browser` |
| [`linux/rootfs/bin/boot-anything-browser`](../linux/rootfs/bin/boot-anything-browser) | In Boot-Anything Linux: mounts the image with memory on top, and runs it |

With a cable plugged in, the browser does not wait for the network; Firefox notices when it is
there. On Wi-Fi, or with a first page in the settings, the network comes first. Inside the image, the graphics driver is loaded first, then the screen and
input devices; sound, cameras and the rest load while Firefox starts.

Inside, [cage](https://github.com/cage-kiosk/cage) shows Firefox full screen on Wayland, `seatd`
gives the browser's user access to the screen and the input devices, and `udev` loads the drivers
for what the PC has. Firefox draws with the GPU through Mesa where a driver fits, and in software
otherwise.

### Why Firefox

Alpine Linux has both Firefox and Chromium. Firefox and everything it needs take 250 MB of
packages (690 MB unpacked); Chromium takes 366 MB (907 MB), because it also brings GTK 4,
GStreamer and more of FFmpeg, and every megabyte is read from the stick or downloaded at each
start. Both browsers isolate websites with the same parts of Linux, user namespaces and seccomp,
which Alpine's kernel offers to normal users; Alpine's Chromium has no setuid helper to fall back
on. In browser.img, each of Firefox's content processes runs as the browser's user, in a user
namespace of its own and under a seccomp filter. Firefox runs on Wayland directly. In a virtual PC, its window is
[open 3.5 seconds](fast-start.md#until-the-browser-is-open) after the firmware is done.

### Size

Alpine 3.25's packages of December 2026:

| Part | Unpacked | In browser.img |
|---|---:|---:|
| Firefox | 278.2 MB | 94.8 MB |
| Graphics (Mesa, LLVM) | 241.4 MB | 74.0 MB |
| Video and audio codecs | 77.3 MB | 25.9 MB |
| Fonts | 67.1 MB | 47.0 MB |
| Kernel modules | 147.2 MB | 28.9 MB |
| Firmware: AMD graphics | 30.8 MB | 30.8 MB |
| Firmware: NVIDIA graphics | 68.2 MB | 68.2 MB |
| Firmware: Intel graphics | 8.6 MB | 8.6 MB |
| Firmware: sound | 62.4 MB | 20.1 MB |
| Icons, keyboard layouts, certificates | 17.7 MB | 2.4 MB |
| Other libraries and programs | 106.5 MB | 39.2 MB |
| Total | 1105.5 MB | 439.9 MB |

The image is 443.6 MB with its padding and the hash tree (3.5 MB). Firmware is compressed by Alpine already, so it does not shrink further.
NVIDIA's firmware is the GSP firmware that `nouveau` needs for cards from 2018 onwards; only the
newest version that the driver knows is kept.

The licence of every package is in `/usr/share/licences.txt` in the image. Firmware may be passed
on under the terms in `WHENCE` of [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware);
Intel's SOF firmware is under the BSD licence.

### Build it yourself

```bash
linux/browser.py                     # writes linux/out/browser.img and prints its root hash
linux/build.py --images linux/out/browser.img
                                     # writes boot-anything-linux.efi, which accepts that image
linux/browser.py --update            # take Alpine's newest packages into browser-packages.lock
```

It needs Python 3.14 and nothing else: the packages come from Alpine's mirror, checked against
the lock, and the image is written in Python. The same locks give the same image. Build the image
first, because the `.efi` file pins it; the kernel and its modules come from `packages.lock`, the
lock of `linux/build.py`, so the two always match.
