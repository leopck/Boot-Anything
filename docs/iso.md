# Start any ISO file

Drop an ISO file on the dashboard, and every PC on your network can start it. You don't have to write it to a stick.

![The boot menu's ISO page, with a list of ISO files](images/iso-menu.png)

## Add one

1. On the dashboard, find **ISO files**.
2. Drop the file there, or choose it.
3. Start a PC from the network and open **ISO** in the menu.

You can also copy files into `data/iso` on the server. With Docker, run `docker cp my.iso boot-anything:/data/iso/`. They show up by themselves.

Nothing is unpacked, so a 5 GB file takes 5 GB and is ready at once.

## What works

These were started from their ISO file in a virtual PC, in January 2027:

| ISO file | How far it got |
|---|---|
| Arch Linux 2026.12.01 | Its command line |
| Debian 13.8 netinst | Installer, loading its parts from the disc |
| Fedora 45 Workstation | Its desktop |
| Fedora 45 Everything netinst | Installer |
| GParted 1.8.1 | Its first question, about the keyboard |
| Linux Mint 27 Xfce | Its desktop |
| Memtest86+ 9.20 | Testing the memory |
| openSUSE Tumbleweed NET | Installer |
| Proxmox VE 9.3 | Installer |
| Ubuntu Server 26.04.1 | Installer |

Systems built like these should work too, such as SystemRescue, EndeavourOS, Kali, AlmaLinux and Rocky Linux. Boot-Anything recognises them by the files on the disc, but nobody has tried them yet.

**A disc that Boot-Anything does not know** starts as a drive that the PC reads over the network. That works for small tools. Most Linux systems lose sight of such a drive while they start.

## What does not work

- **Windows discs.** Add [Windows 11](windows.md) under **Settings** instead. It uses the same file.
- **Alpine Linux discs.** They have no network drivers at the point where they need them. The Alpine Linux in the list of systems is made for this.
- **Secure Boot.** Turn it off on the PC.
- **Wi-Fi, the stick and internet links.** ISO files need a network cable for now.
- **32-bit discs,** on a PC that starts with 64-bit UEFI.

## Memory

A system that starts this way keeps its files in the PC's memory, because there is no disc to read them from. The menu names an estimate for each file. If a PC has too little, you see `No space left on device` or a screen that stays black.

Debian's installer and Proxmox copy the whole disc into memory, so use Debian's small **netinst** file, not the DVD.

## How it works

A disc's own boot loader would look for the disc in a drive. So Boot-Anything reads the file list of the ISO file, finds the kernel and the initrd, and starts those itself. It then tells the system where the rest is, in the way that its family understands:

| Family | Recognised by | How it gets the rest |
|---|---|---|
| Arch Linux | `*/x86_64/airootfs.*` | `archiso_http_srv=` |
| Ubuntu, Linux Mint | `casper/` | `iso-url=`, the whole disc |
| Debian live, GParted, Kali | `live/*.squashfs` | `fetch=` |
| Fedora live | `LiveOS/squashfs.img` | `root=live:` |
| Fedora, Red Hat installers | `images/install.img` | `inst.stage2=` |
| openSUSE installers | `boot/x86_64/loader/` | Its own servers, or `install=` for a large disc |
| Proxmox | `boot/linux26` | The disc in memory, at `/proxmox.iso` |
| Debian installer | `install.amd/` | The disc's files in memory, at `/cdrom` |

The code is in [`isos.py`](../bootanything/isos.py) and [`iso9660.py`](../bootanything/iso9660.py).

**Something does not start?** [Open an issue](https://github.com/leopck/Boot-Anything/issues) with the name of the file, where to download it, and a photo of the screen.
