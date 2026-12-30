# Starting over Wi-Fi

PCs cannot start from the network over Wi-Fi: PXE needs a cable, and iPXE has drivers for very few
Wi-Fi cards. Boot-Anything Wi-Fi works around that the way [LinuxBoot](https://www.linuxboot.org) does:
a small Linux does the network part, with Linux's own drivers, and then starts the chosen system
with `kexec`. Unlike LinuxBoot, it does not replace the PC's firmware. It is one file,
`boot-anything-wifi.efi`, on a USB stick or on the PC's own EFI partition, and the firmware starts it
like any other boot loader.

1. It loads the drivers and firmware for the PC's network adapters.
2. With a network cable plugged in, it uses that. Otherwise it lists the Wi-Fi networks it finds
   and asks for the password. WPA2 and WPA3 networks with a password work.
3. It asks Boot-Anything which systems can start this way, and shows them with the same look as the
   network boot menu.
4. It downloads the chosen system, and starts it.

![Boot-Anything Wi-Fi's menu, with Ubuntu over the Wi-Fi network "Boot-Anything Test"](images/wifi-systems.png)

## Put it on a USB stick

You need a USB stick formatted as FAT32, which almost every stick is when new.

1. Download `boot-anything-wifi.efi` from Boot-Anything's website. The website offers the file that your
   server has in `data/secureboot/boot-anything-wifi.efi`, signed with your key if you built it so
   (see [Build it yourself](#build-it-yourself)); without one, it links to the file attached to
   Boot-Anything's latest release on GitHub, which is not signed.
2. Copy it to the stick as `EFI/BOOT/BOOTX64.EFI`. Create the two folders if they are not there.
3. Start the PC from the stick, often with F12, F9 or Esc while it turns on.

To start it from the PC's own disk instead, copy the file into the EFI partition, for example as
`EFI/boot-anything/boot-anything-wifi.efi`, and add an entry to the firmware's boot menu, for example with
`efibootmgr` on Linux or `bcdedit` on Windows. The file is about 85 MB; a Windows EFI partition
of 100 MB may not have room. A build with only your Wi-Fi card's maker is smaller; see
[Build it yourself](#build-it-yourself).

With Secure Boot on, sign it with your server's key first and enroll that key once; see
[Secure Boot](secure-boot.md#your-own-key).

## Settings on the stick

To skip the questions, put a file called `boot-anything-wifi.txt` next to the `.efi` file:

```
network = Name of the Wi-Fi network
password = its password
server = 192.168.1.20:8080
```

The server is the address that Boot-Anything's website shows, without `http://`. When you type a
password on screen, Boot-Anything Wi-Fi offers to store it in this file.

> [!WARNING]
> The password is stored as plain text. Anyone who has the stick can read it.

## What it can start

Boot-Anything lists only systems that can start from what Boot-Anything Wi-Fi brings along, because the next
system starts without a network: it brings up its own drivers from scratch, and the start-up part
of most systems cannot join a Wi-Fi network.

| System | Over Wi-Fi |
|---|---|
| Ubuntu 26.04, Ubuntu 24.04 | Yes. Boot-Anything Wi-Fi brings the whole system along, about 600 MB, so the PC needs 5 GB of memory. It runs without a network. |
| Your own systems | They start as written in the settings, and get no network from Boot-Anything Wi-Fi. |
| Debian desktop, GParted, Clonezilla, SystemRescue, Arch Linux, Alpine Linux | No. They download the rest of their system themselves while they start, and cannot do that over Wi-Fi. |
| Ubuntu Server, Debian, Fedora, openSUSE installers, netboot.xyz | No. They need the network while they start, before they could join a Wi-Fi network. |
| Windows 11 setup, Windows from a network disk | No. Windows starts only through the firmware or iPXE, and its network disk needs the network all the time. |
| Memory test | No. It is a program for the firmware, not a Linux kernel, so `kexec` cannot start it. |

Boot-Anything Wi-Fi cannot start programs for the firmware, such as the memory test, at all. Storing the
chosen program on the stick and restarting into it would work only if the firmware lets a running
system choose the next start; many PCs ignore that one-time choice for USB sticks, so it is not
dependable enough to offer.

### Status

Seen working in a virtual PC: joining a simulated WPA2/WPA3 network from the settings file and by
typing the password, storing it on the stick, the menu, downloading Ubuntu 26.04 over Wi-Fi,
starting it with `kexec`, and logging in with the password from Boot-Anything's settings.

Alpine Linux would need its packages on the stick or in memory as well, because it installs
them from the internet while it starts. That is not done yet.

## Wi-Fi cards

The firmware for Wi-Fi cards comes from Alpine Linux's `linux-firmware` packages, which collect
what the makers allow to be passed on, each under its own licence (see `WHENCE` in
[linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware)). Boot-Anything keeps only the
files for Wi-Fi cards that PCs have, and for Intel only the newest version that the kernel can use.

| Maker | Cards | Firmware in the file |
|---|---|---|
| Intel | Wireless-AC and Wi-Fi 6, 6E, 7 (`iwlwifi`) | 15.6 MB |
| Realtek | `rtw88`, `rtw89`, older `rtlwifi` and USB sticks; also Realtek network cables | 8.2 MB |
| MediaTek | MT7921, MT7922, MT7925 and USB sticks (`mt76`) | 9.3 MB |
| Qualcomm | QCA6174, QCA9377, WCN6855, WCN7850 (`ath10k`, `ath11k`, `ath12k`), `ath9k` | 13.5 MB |
| Broadcom | PCIe and USB cards (`brcmfmac`) | 3.3 MB |

Numbers are for Alpine 3.25's packages of November 2026. The kernel with its drivers adds about
30 MB. Wi-Fi in a few Broadcom laptops needs `wl`, a driver whose licence does not allow passing it
on; those cards do not work.

## What it exposes

- `boot-anything-wifi.txt` holds the Wi-Fi password in plain text.
- `/boot/wifi.json` on the server lists the systems, like the boot menu does, and is readable by
  everybody on the local network. It holds no Wi-Fi details.
- Boot-Anything Wi-Fi has to turn on `kexec` in its own kernel, and starts whatever the server names.
  With Secure Boot on and your key enrolled, a PC therefore trusts your server for the next system,
  as it trusts Boot-Anything's iPXE.

## Firmware with its own Wi-Fi

Some business laptops can join Wi-Fi in their firmware settings, for example HP's
[preboot Wi-Fi](https://h10032.www1.hp.com/ctg/Manual/c06630499.pdf). They use it for their
maker's recovery service. If yours also offers *HTTP Boot* over Wi-Fi with an address you can type,
try `http://192.168.1.20:8080/boot/signed/snponly-shim.efi` with your server's address. This was
not tried on real hardware: iPXE then needs the firmware's Wi-Fi driver to offer the same interface
as a wired one, which not every firmware does.

## Build it yourself

```bash
linux/build.py                         # writes linux/out/boot-anything-wifi.efi
linux/build.py --wifi intel,realtek    # only those makers' cards
linux/build.py --key data/secureboot/key --output data/secureboot/boot-anything-wifi.efi
                                       # signed for Secure Boot, offered by the website
linux/build.py --update                # take Alpine's newest packages into linux/packages.lock
```

It needs python3, `rsvg-convert` and Pillow for the menu's fonts and icons, and a compiler for
x86-64, the same as [`ipxe/build.sh`](../ipxe/build.sh). Everything else comes from Alpine Linux
packages, which `linux/packages.lock` pins by version and checksum, so the same lock gives the
same file.

| Path | What it does |
|---|---|
| [`linux/build.py`](../linux/build.py) | Takes the kernel, drivers, firmware and programs out of Alpine's packages, and joins them with systemd's stub into one `.efi` file |
| [`linux/rootfs/init`](../linux/rootfs/init) | The first program: mounts the basics, then runs `boot-anything-wifi` |
| [`linux/rootfs/bin/boot-anything-wifi`](../linux/rootfs/bin/boot-anything-wifi) | Joins the network, asks Boot-Anything, downloads, and starts the system with `kexec` |
| [`linux/bdmenu/`](../linux/bdmenu) | Draws each page on the screen, with the fonts and icons of the network boot menu |
| [`bootanything/wifi.py`](../bootanything/wifi.py) | Writes `/boot/wifi.json`: the systems that can start over Wi-Fi |

### Why not u-root

[u-root](https://github.com/u-root/u-root) (BSD-3-Clause) is what LinuxBoot uses, and its
[webboot](https://github.com/u-root/webboot) does nearly this: it joins Wi-Fi and starts ISO files
with `kexec`. It is written in Go, and still runs `wpa_supplicant` for Wi-Fi. Boot-Anything uses
Alpine's packages instead: busybox, `wpa_supplicant`, `kexec-tools` and `jq`, which Alpine keeps
up to date and patches, plus one shell script and one small C program for the menu. That needs no
Go toolchain, and a newer kernel or firmware is one `--update` away.

### Test it in a virtual PC

`tests/start_wifi_file.py FILE` starts a finished file, and waits until its menu is on the screen. Every
release passes this test.

`linux/build.py --test-access-point` adds a simulated access point (`mac80211_hwsim` and
`hostapd`) called "Boot-Anything Test", password "correct horse battery", bridged to the virtual
network cable. Start the file from a USB stick in QEMU with an `e1000` network adapter, and
Boot-Anything Wi-Fi finds that network.
