# How fast does the PC start?

The PC's firmware runs first. It checks the hardware, chooses a disk and reads the whole EFI file
before Boot-Anything gets control. This part varies a lot between PCs. The times below start when
the firmware calls the EFI file.

## What the PC loads

1. The firmware reads `boot-anything-linux.efi` (29.7 MB in the build measured here). It contains
   the Linux kernel, the menu, the programs that join the network and the cloud client. Linux
   unpacks the first files with Zstandard.
2. The first picture is the home menu. It uses the screen that the firmware set up. You can use the
   arrow keys and Enter, or press a number. The menu doesn't wait for a network address.
3. In the background, Linux looks for a cable and reads `boot-anything-linux.txt` next to the EFI
   file. It can join a [saved Wi-Fi network](wifi.md) or ask you to choose one when you need it.
   The bottom of the menu shows the connection and address. A PC with a Wi-Fi card can read the
   drivers and firmware it needs from `wifi.img` (64.2 MB). A wired PC without a radio skips it.
4. Only **Browse the web** needs `browser.img`. On a stick or SSD, Linux reads the parts of each
   image it needs as it goes. When starting the browser over the network, it downloads the image
   into memory first. Linux checks each block it uses against a hash in the EFI file. Keep the
   images and the EFI file from the same build.

To go straight to the browser, put `start = browser` and, if you like, `page = https://example.org/`
in `boot-anything-linux.txt`. Use `start = cloud` for cloud sign-in, or `start = menu` for the
home menu. Press an arrow key while the menu is reading the stick to cancel an automatic start.

If you build your own file with `python3 linux/build.py --one-file`, the EFI file includes the
wireless drivers and firmware (89.2 MB with all five makes). It works without `wifi.img`.
The browser still needs its own image.

## Times in virtual PCs

The older Wi-Fi file (`3c233f2be1`, 83.0 MB) unpacked all the wireless drivers and firmware
with XZ on every PC. It waited for the network before asking for the server address.

On GitHub Actions, both files ran on the same Intel Xeon 6973P-C with KVM. QEMU gave each PC two
virtual CPUs, 4 GB of memory and an emulated Intel e1000e network adapter. These are medians in
seconds. No physical PC was timed.

| After the firmware hands over | Old Wi-Fi file | Boot-Anything Linux |
|---|---:|---:|
| First page ready for a key | 6.202 | 0.724 |
| Network address assigned | 6.190 | 1.849 |

The home menu was visible at 0.722 s. That misses the 0.5 s goal for the first picture, but the
menu was ready before the 1 s goal. In a separate run, finding PCI devices took 0.205 s. With a
virtio network adapter instead of the e1000e, the PC had an address at 1.170 s instead of 1.852 s.
These numbers include the cost of emulating the hardware.

### Until the browser is open

With `start = browser`, on GitHub's AMD EPYC 9V74 with KVM, two virtual CPUs, 4 GB of memory and a
virtio network adapter. Medians of five starts, in seconds after the firmware hands over:

| Step | Time |
|---|---:|
| Menu | 0.58 |
| Network address assigned | 1.03 |
| Browser window drawn | 3.45 |

Of these 3.45 seconds, the screen, the keyboard and the drivers were ready after about 1.1 on Linux's
own clock, and Firefox took the rest. A real PC has a faster graphics chip but also more devices to set
up, and a USB stick is slower than the virtual disk used here.

An earlier version took 15 seconds. It had no name for the PC, and Firefox waited 10 seconds for the
network to tell it one. It also waited for a time server that the network blocked. Waiting is worth
looking for before computing.

We also ran each file three times on the same Apple M4 Pro with QEMU 11.2, Ubuntu's OVMF 2024.02
and the same virtual hardware. TCG translates x86 instructions on the Mac. Use these medians in
seconds only to compare the two builds.

| After the firmware hands over | Old Wi-Fi file | Boot-Anything Linux |
|---|---:|---:|
| Kernel starts | 0.158 | 0.065 |
| First Linux program starts | 7.166 | 2.337 |
| First picture | 7.321 | 2.480 |
| First page ready for a key | 11.537 | 2.481 |
| Network address assigned | 11.486 | 4.051 |

These measurements use a cable. Joining Wi-Fi and opening a browser take additional work. In a
separate USB test in QEMU, Boot-Anything joined a simulated WPA3 network, downloaded Ubuntu 26.04
from an HTTP server and started it with `kexec`. Ubuntu reached the login prompt.

## Getting there sooner on your PC

- In your BIOS or UEFI settings, put the Boot-Anything disk first. Otherwise the PC may wait for
  another disk or for a network boot that never answers.
- Try **Fast Boot**. Some PCs then skip checking USB devices. Turn it back off if the PC can't find
  the stick or the keyboard. You don't need to turn off Secure Boot for speed.
- Use the PC's SSD, or plug a fast USB stick directly into a fast port. The firmware's reading
  speed matters more than a speed test in a running system. For example, *if* the firmware reads
  at 20 MB/s, just reading the file would take about 29.7 / 20 = 1.5 seconds, down from
  83.0 / 20 = 4.2 seconds. Those are calculations, not measurements.

## Measure it yourself

Choose **Power** on the home menu and look under **This start**. Linux shows how long it took to
reach its first program, draw the menu and get a network address. All three times count from
when Linux started its own clock. Don't add them together. That clock starts later than the
firmware handover used in the tables. If you had to type a Wi-Fi password, the network time
includes that wait.

The firmware time comes from the PC or its boot loader when available. **About** means the menu
estimated the time before Linux from the processor's counter. Firmware can reset that counter,
so check the estimate against a clock. **Not known** means the PC didn't supply a usable time.

To include the firmware, film the power button and screen together. Count frames from the press to
when you can see the menu, then divide by the camera's frames per second. For a browser start,
count to the first window separately. Repeat a few times with the PC fully off before each start.

To compare EFI files on the same x86-64 Linux PC, install QEMU and OVMF (`qemu-system-x86` and
`ovmf` on Ubuntu). Use an account with access to `/dev/kvm`. From the project folder:

```sh
python3 tests/measure_start.py --accel kvm --runs 5 linux/out/boot-anything-linux.efi
python3 tests/start_linux_file.py --picture home.png linux/out/boot-anything-linux.efi
```

Use an unsigned build. The first command adds timing marks to a temporary copy, leaving your file
alone. It times the EFI and kernel entry points, the first Linux program, a completed page, the
first wait for a key and the end of DHCP setup over a virtual serial port. The `before` column
includes starting QEMU, its firmware checks and the file read. `handover` is zero. The program
prints every run and the median of each column. The second command needs Pillow and takes a
screenshot of the unmodified build.

For a closer look, replace `--runs 5` with `--profile --runs 1`. It prints kernel calls that took
at least a millisecond and the start and end of DHCP. Use `--nic virtio-net-pci` to compare a
virtual network adapter with the default e1000e. On a non-x86 computer use `--accel tcg`; pass
`--code` and `--variables` with paths to a matching pair of OVMF files if they're elsewhere.
