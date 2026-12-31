# The Boot-Anything stick

One USB stick that turns on almost any PC, whatever is on its disk:

- **Browse the web** with Firefox, a few moments after the firmware is done. Nothing is installed, and nothing is kept.
- **Start from your cloud:** load a system from your own OneDrive or Google Drive, with no server near you.
- **Start from your Boot-Anything server,** by cable or Wi-Fi.

It holds a small Linux, which the PC's firmware starts like any other boot loader. The PC's own disk is left alone.

![The home menu of the stick](images/home.png)

## Make one

1. Download the stick:
   - **From your server:** on the dashboard, under **Start from a USB stick**. This one already knows the server's address. The server needs the **Web browser** first; add it under **Settings**.
   - **Without a server:** [boot-anything-stick.img](https://github.com/leopck/Boot-Anything/releases/latest/download/boot-anything-stick.img) from the latest release.
2. Write the file to a stick of 1 GB or more with [balenaEtcher](https://etcher.balena.io), Raspberry Pi Imager, or on Linux `sudo dd if=boot-anything-stick.img of=/dev/sdX bs=4M conv=fsync`. **This erases the stick.**
3. Turn off Secure Boot in the PC's firmware settings, or [sign the stick with your own key](secure-boot.md#your-own-key). If Windows uses BitLocker, have its recovery key ready before you change this.
4. Start the PC from the stick, often with F12, F9 or Esc while it turns on.

You need a UEFI PC with a 64-bit Intel or AMD processor, which is nearly every PC since about 2012, and 4 GB of memory. Systems from the cloud or the server need 5 GB.

## Settings

The stick has a text file, `EFI/BOOT/boot-anything-linux.txt`. Open it on any computer, and remove the `#` in front of the lines you want:

| Line | What it does |
|---|---|
| `start = browser` | Opens the browser by itself. `cloud` opens the cloud sign-in, and `menu` waits in the home menu |
| `page = https://example.org/` | The first page of the browser |
| `network = …` and `password = …` | Joins this Wi-Fi without asking |
| `server = 192.168.1.20:8080` | The Boot-Anything server, as its website shows it |
| `keyboard = de` | The keyboard layout |

Press an arrow key right after the menu appears to stop an automatic start.

> [!WARNING]
> The file is plain text. Anyone who has the stick can read a Wi-Fi password in it. Boot-Anything stores one only if you choose **Remember on this stick**.

## Put it on the PC's own disk

An SSD starts faster than a stick. The files need a FAT32 partition of 1 GB; the partition that Windows made for its own boot loader is usually too small. On a PC with free space on its disk:

1. Make a new FAT32 partition of 1 GB, for example with GParted from the Boot-Anything menu.
2. Copy the folder `EFI` from the stick to it.
3. Add an entry for it to the firmware's boot menu. On Linux: `sudo efibootmgr --create --disk /dev/nvme0n1 --part 5 --label Boot-Anything --loader '\EFI\BOOT\BOOTX64.EFI'`, with your disk and partition number.

`efibootmgr --create` puts the new entry first. Change the order in the firmware's settings if Windows should stay first.

## What is on it

| File in `EFI/BOOT` | What it is |
|---|---|
| `BOOTX64.EFI` | Linux, the home menu, the network and the cloud sign-in: about 30 MB, so that the firmware loads it quickly |
| `wifi.img` | Drivers and firmware for Wi-Fi cards. Read only on PCs that have one |
| `browser.img` | Firefox, and drivers for graphics and sound. Read only when you open the browser |
| `boot-anything-linux.txt` | The settings above |

The three programs belong together. `BOOTX64.EFI` knows the checksums of the two images, and Linux checks every block of them as it reads it. If an image was damaged, swapped or comes from another version, it does not start. This protects you only as far as `BOOTX64.EFI` itself is trusted: anyone who can write to the stick can replace that too, unless Secure Boot checks it with your own key.

## More

- [How fast it starts](fast-start.md), and how to make your PC faster
- [The browser](browser.md): what works and what does not
- [Starting from your cloud](cloud.md)
- [Wi-Fi](wifi.md): cards, networks and what can start
- A smaller stick that only opens the [network boot menu](usb-and-internet.md#make-a-usb-stick), for Windows and the games
