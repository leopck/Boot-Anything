# How it works

What happens when a PC starts from the network, which part of the code does what, and how to change it.

![A PC starts Ubuntu, while the dashboard shows each step](images/start.gif)

```mermaid
sequenceDiagram
    participant PC
    participant Router
    participant Server as Boot-Anything
    PC->>Router: Which address can I use? (broadcast)
    Router-->>PC: Use 192.168.1.50
    Server-->>PC: Boot from me (dnsmasq, proxy DHCP)
    PC->>Server: snponly.efi (TFTP)
    Note over PC: iPXE starts
    PC->>Server: autoexec.ipxe (TFTP), then menu.ipxe (HTTP)
    Note over PC: The menu opens
    PC->>Server: Kernel and initrd of the chosen system (HTTP)
    Note over PC: The system starts
    PC->>Server: The rest of the system (HTTP)
```

The router and Boot-Anything both answer the first broadcast. The router gives the address, and Boot-Anything adds only the name of the boot file. That is why nothing on the router has to change.

## The parts

| Path | What it does |
|---|---|
| [`bootanything/app.py`](../bootanything/app.py) | Connects the parts, and checks every five seconds that the network is still the chosen one |
| [`bootanything/catalog.py`](../bootanything/catalog.py) | Lists the systems and how each one starts |
| [`bootanything/downloads.py`](../bootanything/downloads.py) | Finds the current version of each system, downloads it and checks it |
| [`bootanything/menu.py`](../bootanything/menu.py) | Fills in [`menu.ipxe.in`](../bootanything/menu.ipxe.in), and writes Ubuntu's cloud-init settings |
| [`bootanything/isos.py`](../bootanything/isos.py), [`iso9660.py`](../bootanything/iso9660.py) | Recognise [ISO files](iso.md), and read files straight out of them |
| [`bootanything/netboot.py`](../bootanything/netboot.py) | Runs dnsmasq for DHCP and TFTP |
| [`bootanything/fileshare.py`](../bootanything/fileshare.py) | Runs Samba, and writes the script that connects the [Windows setup](windows.md) to it |
| [`bootanything/images.py`](../bootanything/images.py) | Keeps [Windows desktops](desktops.md), their versions and the computers that use them |
| [`bootanything/iscsi.py`](../bootanything/iscsi.py), [`scsi.py`](../bootanything/scsi.py), [`layers.py`](../bootanything/layers.py) | Serve those images as network disks, with a layer of changes for each computer |
| [`bootanything/prepare.py`](../bootanything/prepare.py) | The script that puts Windows on a network disk |
| [`bootanything/hardware.py`](../bootanything/hardware.py), [`rules.py`](../bootanything/rules.py), [`wake.py`](../bootanything/wake.py), [`autoinstall.py`](../bootanything/autoinstall.py) | Hardware reports, one-time starts, wake-up and [automatic installs](fleet.md) |
| [`bootanything/media.py`](../bootanything/media.py), [`remote.py`](../bootanything/remote.py) | The [USB stick and internet links](usb-and-internet.md) |
| [`bootanything/secureboot.py`](../bootanything/secureboot.py), [`signedboot.py`](../bootanything/signedboot.py), [`wifi.py`](../bootanything/wifi.py) | [Secure Boot](secure-boot.md), and what the [small Linux](wifi.md) can start |
| [`bootanything/cloud.py`](../bootanything/cloud.py) | Fills [your cloud](cloud.md) with systems |
| [`bootanything/pc_report.py`](../bootanything/pc_report.py) | The [PC report](fleet.md#pc-report) to print or share |
| [`bootanything/mcp.py`](../bootanything/mcp.py), [`ai_tools.py`](../bootanything/ai_tools.py), [`mcp_stdio.py`](../bootanything/mcp_stdio.py) | What [AI assistants](ai-assistants.md) can read and do |
| [`bootanything/games.py`](../bootanything/games.py) | Finds the files that the games need |
| [`bootanything/network.py`](../bootanything/network.py) | Finds network interfaces on Linux and macOS |
| [`bootanything/computers.py`](../bootanything/computers.py) | Follows each computer and writes the hints |
| [`bootanything/server.py`](../bootanything/server.py) | Serves the website, its API and the boot files |
| [`bootanything/web/`](../bootanything/web) | The website, without a build step |
| [`ipxe/`](../ipxe) | The graphical menu: a patch for iPXE, the drawing code, the hardware report, fonts and icons |
| [`apps/`](../apps) | The [games](apps.md), and the small platform that runs them without an operating system |
| [`linux/`](../linux) | Builds the small Linux of [the stick](stick.md), and the browser |

## How the dashboard follows a computer

File addresses in the menu contain the computer's network address, such as `/boot/from/52-54-00-12-34-56/systems/ubuntu/squashfs`. Every request then says which computer made it, even if its IP address changes when the system starts.

A system counts as started when it asks for the first file that only a running system needs. For systems that load from the internet, the menu reports the start itself, and Boot-Anything sees nothing after that.

## Add a system

For yourself, use **Add a system of your own** in the setup. To add one for everybody:

1. Add a `System` to `SYSTEMS` in `bootanything/catalog.py`. Set `first_file` to the first file it asks for after its kernel and initrd.
2. If Boot-Anything should store it, add a function that returns its `Release` to `RELEASES` in `bootanything/downloads.py`. It must check against a checksum that the project publishes.
3. Start it in a virtual PC: `sudo tests/boot.sh YOUR_SYSTEM started`.

Icons are in `ICONS` and `LOGO_COLOURS` in `ipxe/assets.py`. A new one needs an iPXE build with `ipxe/build.sh`, which also writes the website's copy.

## Change the boot menu's look

Colours are in `PALETTE` in `ipxe/assets.py`, and the layout is at the top of `ipxe/menu_gui.c`. A picture for a system's panel is `bootanything/boot/pictures/ID.png`, best at 960x540. Run `ipxe/build.sh` afterwards. Set `IPXE_SOURCE` to keep the iPXE source between builds, which makes the next ones much faster.
