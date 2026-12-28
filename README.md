# BootDeck

**Start any PC on your network without a USB stick.** Pick what you need on the PC's screen: a live Linux, an installer, a repair tool, a Windows 11 that lives on your server, or a quick game. You choose what is on offer in a short web setup, and your router stays as it is.

![BootDeck's boot menu on a PC, showing the games section](docs/images/menu.png)

**Start and repair**
- **Set up in four steps,** next to your router. Nothing on the router has to change.
- **See where a PC is stuck.** The dashboard follows each computer as it starts, and says what to try when one stops.
- **Know the hardware.** Memory modules, disks and serial numbers show up at every start, with a warning when something is missing.
- **Rescue from your chair.** Choose what a PC starts next, once, and wake it over the network.

**Install**
- **Linux and Windows 11.** Bring Microsoft's ISO, and BootDeck starts the setup from it, with extra drivers if a computer needs them.
- **By itself, if you like.** Rules by model or serial number install Ubuntu, Debian or Fedora on empty PCs.

**Run without disks**
- **[Windows desktops from your server](docs/desktops.md).** Many PCs start one Windows, fresh every time, with a shared disk for games, as in a cyber cafe.

**Almost any way in**
- **No network boot?** Start from a [USB stick or the PC's own disk](docs/usb-and-internet.md).
- **No cable?** A small Linux on a stick [joins your Wi-Fi](docs/wifi.md).
- **Not at home?** Open the menu [over the internet](docs/usb-and-internet.md), with a link per place.
- **Secure Boot on?** Use [iPXE's officially signed files](docs/secure-boot.md), or a key of your own.

## Quick start

You need a Linux server or a Mac on the same network as the computers, and a network cable for each computer you want to start.

### Docker, on Linux

```bash
git clone https://github.com/leopck/bootdeck.git
cd bootdeck
docker compose up -d --build
docker compose logs bootdeck
```

Open the setup link from the log.

> [!IMPORTANT]
> BootDeck needs the host's own network, so Docker Desktop on macOS and Windows does not work. On a Mac, use the steps below.

### Without Docker, on Linux or macOS

```bash
# macOS
brew install dnsmasq
# Debian or Ubuntu
sudo apt install python3 dnsmasq-base libarchive-tools

# Only for Windows 11 and desktops. macOS:
brew install samba
# Debian or Ubuntu
sudo apt install samba 7zip

git clone https://github.com/leopck/bootdeck.git
cd bootdeck
./start.sh
```

The setup opens in your browser. BootDeck asks for your password in the terminal when network boot starts, because answering computers that have no address yet needs administrator rights.

## Setup

| 1. Choose the network | 2. Choose the systems |
|---|---|
| ![Choosing the network](docs/images/network.png) | ![Choosing the systems](docs/images/systems.png) |
| **3. Set your preferences** | **4. Check and start** |
| ![Setting the Ubuntu password and what happens when nobody presses a key](docs/images/preferences.png) | ![A preview of the boot menu before starting](docs/images/review.png) |

You can change everything later under **Settings**. Computers that are already running are not affected.

## Start a computer

1. **Connect a network cable** to the same router. Without one, see [Wi-Fi](docs/wifi.md).
2. **Turn off Secure Boot** in the BIOS settings, and turn on network boot, also called PXE. To leave Secure Boot on, see [Secure Boot](docs/secure-boot.md).
3. **Open the boot menu** while the computer turns on, often with F12, and choose the network entry for **IPv4**.

The dashboard shows the computer as soon as it asks to start:

![The dashboard, with two computers that run Windows from the server](docs/images/dashboard.png)

## What you can start

| Section | Systems | Loads from |
|---|---|---|
| **Desktops** | [Your own Windows 11](docs/desktops.md), shared by many PCs | Your server |
| **Run** | Ubuntu 26.04, Debian desktop, Alpine Linux | Your server |
| **Repair** | Memtest86+, SystemRescue, GParted, Clonezilla, Ubuntu 24.04 | Your server |
| **Install** | Ubuntu Server, Debian, Fedora, Arch Linux, openSUSE, and many more through [netboot.xyz](https://netboot.xyz) | The internet; Arch starts from your server |
| **Install** | [Windows 11](docs/windows.md), from Microsoft's ISO | Your server |
| **Games** | Sundown Rally, LAN Lounge, Doom with Freedoom's levels, and a Game Boy with free games | Your server; they need [no operating system](docs/apps.md) |
| **Your own** | Any Linux with a kernel and an initrd on a web server | Wherever you keep it |

Systems under **Run** and **Repair** work in memory and install nothing. Repair tools can still change disks when you tell them to, and installers can erase them.

| Sundown Rally | LAN Lounge |
|---|---|
| ![A race through a desert at sundown](docs/images/racing.png) | ![A cyber cafe full of customers](docs/images/tycoon.png) |

## When a computer does not start

| What you see | What to do |
|---|---|
| `Media not present`, or no link lights | Check the cable and use a LAN port on the router |
| `PXE-E16: No valid offer received` | Check that the dashboard says **Ready for computers**, and choose IPv4, not IPv6 |
| `Blocked by the current security policy` | Turn off Secure Boot |
| A system loads, then the screen stays black or frozen | In the boot menu, open **Repair**, then **If a system freezes** |

More in [Troubleshooting](docs/troubleshooting.md).

## Guides

| I want to | Guide |
|---|---|
| Install Windows 11 from the network | [Windows](docs/windows.md) |
| Run a room of PCs from one Windows | [Desktops](docs/desktops.md) |
| Check hardware, wake PCs, install automatically | [Many computers](docs/fleet.md) |
| Start from a stick, a disk or the internet | [USB and internet](docs/usb-and-internet.md) |
| Start over Wi-Fi | [Wi-Fi](docs/wifi.md) |
| Keep Secure Boot on | [Secure Boot](docs/secure-boot.md) |
| Play, or add my own games | [Games](docs/apps.md) |

> [!NOTE]
> Desktops, Wi-Fi, Secure Boot, internet links, automatic installs and the games are new. They were tested with virtual PCs, not yet on many real ones. [Tell me](https://github.com/leopck/bootdeck/issues) how they work on yours.

## Security

- **The setup link gives full control.** Keep it private. Everything on the website needs it.
- **The files for booting computers are open to your whole network,** because a computer that is starting cannot sign in. They include the Ubuntu password you chose, so use one you use nowhere else.
- **Windows setup files are shared** on TCP port 4450, only while Windows is in the menu or an image is being prepared. The share also takes short reports from the setup, so someone on your network could write to that folder.
- **Desktops use TCP port 3260,** without encryption. A PC gets its disks only when it asks from its own network address.
- **Serial numbers** of your PCs travel over your network at every start.
- **Internet links** open only what a distant PC needs, never the website or the files above. Whoever has a link sees the Ubuntu password.
- **Anyone on the network can start a PC with it.** Use BootDeck on a network you trust, and ask before you use it at work.

## Good to know

- Computers need an Intel or AMD 64-bit processor. The server can also be a Raspberry Pi or another 64-bit Arm machine.
- Every Linux system and tool stored on your server comes from its own project and must match the published checksum. Windows comes straight from Microsoft.
- If the server moves to another network, BootDeck stops and asks first.
- The menu closes the network adapter before a system starts. Without that, a Lenovo laptop with a USB network adapter froze every time.
- Settings and systems are in the `data` folder. Back it up, or delete it to start over.
- To update BootDeck, run `git pull`, then `docker compose up -d --build` or `./start.sh`.

| Option | Environment variable | Default |
|---|---|---|
| `--port` | `BOOTDECK_PORT` | `8080` |
| `--data` | `BOOTDECK_DATA` | `data` |
| | `BOOTDECK_KEY`, to choose the key in the setup link | A random one |

## Development

BootDeck is Python without extra packages, plain JavaScript, and a patch that gives [iPXE](https://ipxe.org) its graphical menu. [How it works](docs/how-it-works.md) explains the parts.

```bash
python3 -m unittest discover tests   # fast tests
docker build -t bootdeck . && sudo tests/boot.sh   # starts a virtual PC through the image, on Linux
ipxe/build.sh    # rebuilds the boot menu's iPXE
apps/build.sh    # rebuilds the games
linux/build.py   # builds the Linux for Wi-Fi
```

## License

[GPL-2.0-or-later](LICENSE), like iPXE. [Doom](apps/README.md) and the Game Boy build on other projects with licenses of their own. The [Figtree](ipxe/fonts/Figtree-OFL.txt) and [JetBrains Mono](ipxe/fonts/JetBrainsMono-OFL.txt) fonts use the SIL Open Font License. Logos are from [Simple Icons](https://simpleicons.org) and belong to their owners. BootDeck is not affiliated with the projects it starts.
