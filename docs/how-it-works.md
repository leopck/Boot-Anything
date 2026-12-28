# How it works

What happens when a PC starts from the network, which part of the code does what, and how to change it.

![A PC starts Ubuntu, while the dashboard shows each step](images/start.gif)

```mermaid
sequenceDiagram
    participant PC
    participant Router
    participant BootDeck
    PC->>Router: Which address can I use? (broadcast)
    Router-->>PC: Use 192.168.1.50
    BootDeck-->>PC: Boot from me (dnsmasq, proxy DHCP)
    PC->>BootDeck: snponly.efi (TFTP)
    Note over PC: iPXE starts
    PC->>BootDeck: autoexec.ipxe (TFTP), then menu.ipxe (HTTP)
    Note over PC: The menu opens
    PC->>BootDeck: Kernel and initrd of the chosen system (HTTP)
    Note over PC: The system starts
    PC->>BootDeck: The rest of the system (HTTP)
```

The router and BootDeck both answer the first broadcast. The router gives the address, and BootDeck adds only the name of the boot file. That is why nothing on the router has to change.

## The parts

| Path | What it does |
|---|---|
| [`bootdeck/app.py`](../bootdeck/app.py) | Connects the parts, and checks every five seconds that the network is still the chosen one |
| [`bootdeck/catalog.py`](../bootdeck/catalog.py) | Lists the systems and how each one starts |
| [`bootdeck/downloads.py`](../bootdeck/downloads.py) | Finds the current version of each system, downloads it and checks it |
| [`bootdeck/menu.py`](../bootdeck/menu.py) | Fills in [`menu.ipxe.in`](../bootdeck/menu.ipxe.in), and writes Ubuntu's cloud-init settings |
| [`bootdeck/netboot.py`](../bootdeck/netboot.py) | Runs dnsmasq for DHCP and TFTP |
| [`bootdeck/fileshare.py`](../bootdeck/fileshare.py) | Runs Samba, and writes the script that connects the [Windows setup](windows.md) to it |
| [`bootdeck/images.py`](../bootdeck/images.py) | Keeps [Windows desktops](desktops.md), their versions and the computers that use them |
| [`bootdeck/iscsi.py`](../bootdeck/iscsi.py), [`scsi.py`](../bootdeck/scsi.py), [`layers.py`](../bootdeck/layers.py) | Serve those images as network disks, with a layer of changes for each computer |
| [`bootdeck/prepare.py`](../bootdeck/prepare.py) | The script that puts Windows on a network disk |
| [`bootdeck/hardware.py`](../bootdeck/hardware.py), [`rules.py`](../bootdeck/rules.py), [`wake.py`](../bootdeck/wake.py), [`autoinstall.py`](../bootdeck/autoinstall.py) | Hardware reports, one-time starts, wake-up and [automatic installs](fleet.md) |
| [`bootdeck/media.py`](../bootdeck/media.py), [`remote.py`](../bootdeck/remote.py) | The [USB stick and internet links](usb-and-internet.md) |
| [`bootdeck/secureboot.py`](../bootdeck/secureboot.py), [`signedboot.py`](../bootdeck/signedboot.py), [`wifi.py`](../bootdeck/wifi.py) | [Secure Boot](secure-boot.md), and what the [Wi-Fi Linux](wifi.md) can start |
| [`bootdeck/games.py`](../bootdeck/games.py) | Finds the files that the games need |
| [`bootdeck/network.py`](../bootdeck/network.py) | Finds network interfaces on Linux and macOS |
| [`bootdeck/computers.py`](../bootdeck/computers.py) | Follows each computer and writes the hints |
| [`bootdeck/server.py`](../bootdeck/server.py) | Serves the website, its API and the boot files |
| [`bootdeck/web/`](../bootdeck/web) | The website, without a build step |
| [`ipxe/`](../ipxe) | The graphical menu: a patch for iPXE, the drawing code, the hardware report, fonts and icons |
| [`apps/`](../apps) | The [games](apps.md), and the small platform that runs them without an operating system |
| [`linux/`](../linux) | Builds the one-file Linux for Wi-Fi |

## How the dashboard follows a computer

File addresses in the menu contain the computer's network address, such as `/boot/from/52-54-00-12-34-56/systems/ubuntu/squashfs`. Every request then says which computer made it, even if its IP address changes when the system starts.

A system counts as started when it asks for the first file that only a running system needs. For systems that load from the internet, the menu reports the start itself, and BootDeck sees nothing after that.

## Add a system

For yourself, use **Add a system of your own** in the setup. To add one for everybody:

1. Add a `System` to `SYSTEMS` in `bootdeck/catalog.py`. Set `first_file` to the first file it asks for after its kernel and initrd.
2. If BootDeck should store it, add a function that returns its `Release` to `RELEASES` in `bootdeck/downloads.py`. It must check against a checksum that the project publishes.
3. Start it in a virtual PC: `sudo tests/boot.sh YOUR_SYSTEM started`.

Icons are in `ICONS` and `LOGO_COLOURS` in `ipxe/assets.py`. A new one needs an iPXE build with `ipxe/build.sh`, which also writes the website's copy.

## Change the boot menu's look

Colours are in `PALETTE` in `ipxe/assets.py`, and the layout is at the top of `ipxe/menu_gui.c`. A picture for a system's panel is `bootdeck/boot/pictures/ID.png`, best at 960x540. Run `ipxe/build.sh` afterwards. Set `IPXE_SOURCE` to keep the iPXE source between builds, which makes the next ones much faster.
