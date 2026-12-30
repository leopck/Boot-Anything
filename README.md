<div align="center">

# Boot-Anything

**Start any PC over the network: Linux, Windows, repair tools, even games.<br>No USB sticks, and no changes to your router.**

[![Test](https://github.com/leopck/Boot-Anything/actions/workflows/test.yml/badge.svg)](https://github.com/leopck/Boot-Anything/actions/workflows/test.yml) ![Python 3.9 to 3.14, no packages needed](https://img.shields.io/badge/Python-3.9%20to%203.14-f4a259) ![Server: Linux or macOS](https://img.shields.io/badge/Server-Linux%20or%20macOS-f4a259) [![License: GPL-2.0-or-later](https://img.shields.io/badge/License-GPL--2.0--or--later-f4a259)](LICENSE)

[Quick start](#quick-start) · [What it can do](#what-it-can-do) · [How it works](#how-it-works) · [Guides](#guides) · [Questions](#questions)

![Moving through Boot-Anything's boot menu on a PC: desktops, live systems, installers, repair tools and games](docs/images/menu.gif)

</div>

Boot-Anything turns one computer in your home, workshop or classroom into a boot server. Every other PC on the same network can then start from it: turn the PC on, choose **network boot**, and this menu appears. Nothing has to be installed on the PC, and its own disk stays as it is until you choose something that changes it.

You set it up in a browser, in four steps. After that, a dashboard shows every PC as it starts, and says what to try when one gets stuck.

## See it work

A PC is turned on and starts Ubuntu from the server. Below its screen, the dashboard follows every step.

![A PC starts Ubuntu over the network, while the dashboard shows each step](docs/images/start.gif)

<sub>Recorded from a virtual PC, and sped up. The other recordings on this page were made the same way, or come from the games themselves.</sub>

## What it can do

| In the menu | What you get |
|---|---|
| **Run** | Ubuntu, a Debian desktop or Alpine Linux in memory. Nothing is installed. |
| **Repair** | Test the memory, rescue files, change partitions, copy disks. |
| **Install** | Ubuntu, Debian, Fedora, Arch, openSUSE and [Windows 11](docs/windows.md), or [by itself](docs/fleet.md#automatic-installs) by model or serial number. |
| **Desktops** | [One Windows 11 on the server](docs/desktops.md) that many PCs run at once, fresh at every start. |
| **Look after PCs** | [See the hardware](docs/fleet.md) of every PC and what changed in it, wake PCs up, and choose what they start next. |
| **Play** | [Four games](docs/apps.md) that need no operating system at all. |

### One Windows for a whole room

![Two PCs start the same Windows 11 from the server at the same time](docs/images/windows.gif)

Install Windows and your programs once, and every PC starts them from the server, as in a cyber cafe or a computer lab.

- **Every start is fresh.** What somebody changes, deletes or breaks is gone at the next start.
- **Games have their own disk,** shared by all PCs and updated separately.
- **Changes come in versions.** Update Windows on one PC, save, and the others get it when they restart. If something went wrong, go back a version.
- **It takes little space.** Two PCs that run a 17 GB Windows need 17 GB, plus what each one changes. In a test that was less than 100 MB per PC.

[Guide to Windows desktops](docs/desktops.md)

### Games before the operating system

These run directly on the PC's firmware and load in seconds. Leave one, and you are back in the menu.

| Sundown Rally | LAN Lounge |
|---|---|
| <img src="docs/images/racing.gif" width="480" alt="Racing through a desert at sundown"> | <img src="docs/images/tycoon.gif" width="480" alt="A cyber cafe growing from a back room to a grand hall"> |
| Three tracks, three rivals. Made for Boot-Anything. | Run a cyber cafe, from two old PCs to a grand hall. Made for Boot-Anything. |
| **Doom** | **Game Boy** |
| <img src="docs/images/doom.gif" width="480" alt="Doom with the levels of Freedoom"> | <img src="docs/images/gameboy.gif" width="480" alt="Tobu Tobu Girl on the Game Boy"> |
| With the free levels of [Freedoom](https://freedoom.github.io), or your own `doom.wad`. | With three free games, and any `.gb` files that you own. |

[Guide to the games](docs/apps.md)

### Know what is inside every PC

<img src="docs/images/hardware.png" width="620" alt="The dashboard warns that a memory module is missing, and lists the PC's hardware">

<sub>Shown with example data.</sub>

UEFI PCs report their memory modules, disks, serial numbers and disk health each time they open the menu. Boot-Anything remembers the last report and warns when something is missing. From the same page you can wake a PC, or choose what it starts next, once.

[Guide to many computers](docs/fleet.md)

### Almost any way in

| Your PC | How it starts |
|---|---|
| Has a network cable and network boot | From its boot menu. Nothing to prepare. |
| Cannot start from the network | From a [USB stick](docs/usb-and-internet.md#make-a-usb-stick), which the dashboard makes for you |
| Should always show Boot-Anything | From [its own disk](docs/usb-and-internet.md#add-boot-anything-to-the-pcs-own-disk), as one more entry in its boot menu |
| Has only Wi-Fi | With [a small Linux on a stick](docs/wifi.md) that joins your Wi-Fi |
| Is somewhere else | [Over the internet](docs/usb-and-internet.md#reach-boot-anything-over-the-internet), with a private link for each place |
| Must keep Secure Boot on | With [iPXE's officially signed files](docs/secure-boot.md), or a key of your own |

## Quick start

You need a Linux computer or a Mac that stays on while PCs start, and a network cable for each PC.

### With Docker, on Linux

```bash
git clone https://github.com/leopck/Boot-Anything.git
cd Boot-Anything
docker compose up -d --build
docker compose logs boot-anything
```

Open the setup link from the log.

> [!IMPORTANT]
> Boot-Anything needs the host's own network, so Docker Desktop on macOS and Windows does not work. On a Mac, use the steps below.

### Without Docker, on Linux or macOS

```bash
# macOS
brew install dnsmasq
# Debian or Ubuntu
sudo apt install python3 dnsmasq-base libarchive-tools

# Only for Windows. macOS:
brew install samba
# Debian or Ubuntu
sudo apt install samba 7zip

git clone https://github.com/leopck/Boot-Anything.git
cd Boot-Anything
./start.sh
```

The setup opens in your browser. Boot-Anything asks for your password in the terminal when network boot starts, because answering computers that have no address yet needs administrator rights.

### Four steps in the browser

| 1. Choose the network | 2. Choose the systems |
|---|---|
| ![Choosing the network](docs/images/network.png) | ![Choosing the systems, with their sizes](docs/images/systems.png) |
| **3. Set your preferences** | **4. Check and start** |
| ![Setting the Ubuntu password, what starts by itself, and Secure Boot](docs/images/preferences.png) | ![A preview of the boot menu before starting](docs/images/review.png) |

Boot-Anything then downloads what you chose, checks it, and is ready. You can change everything later under **Settings**; PCs that are already running are not affected.

### Start the first PC

1. **Connect a network cable** to the same router.
2. **Turn off Secure Boot** in the BIOS settings, and turn on network boot, also called PXE. To leave Secure Boot on, see [Secure Boot](docs/secure-boot.md).
3. **Open the boot menu** while the PC turns on, often with F12, and choose the network entry for **IPv4**.

![The dashboard, with two computers that run Windows from the server](docs/images/dashboard.png)

## How it works

Every PC can ask the network for something to start; this is called PXE. Boot-Anything answers that question, and your router keeps doing everything else.

```mermaid
flowchart LR
    You["You, in a browser"] -->|"setup and dashboard"| Website
    subgraph Server["Your server"]
        Website["Website<br/>and boot menu"]
        Systems[("Systems<br/>and games")]
        Disks[("Windows images<br/>and game disk")]
        First["First answer<br/>dnsmasq"]
    end
    Router["Your router,<br/>unchanged"] -->|"network address"| PC
    First -->|"1. iPXE"| PC["Any PC"]
    Website -->|"2. the menu"| PC
    Systems -->|"3. what you chose"| PC
    Disks -->|"or a network disk"| PC
    Projects["Ubuntu, Debian, Microsoft and others"] -->|"checked downloads"| Systems
```

1. **The PC asks the network,** and gets two answers. The router gives it an address, as always. Boot-Anything adds only the name of a file to load. That is why nothing on the router has to change.
2. **iPXE takes over.** This small boot program is open source, and Boot-Anything adds the graphical menu and the hardware report to it. It loads the menu from the server.
3. **You choose.** Linux systems load into memory, installers load from their makers, and Windows desktops start from a disk on the server.
4. **The dashboard follows along,** because each PC asks for its files under its own name.

### How many PCs share one Windows

```mermaid
flowchart BT
    V1["Version 1: Windows 11"] --> V2["Version 2: with your programs"]
    V2 --> A["PC 1: its own changes,<br/>gone at the next start"]
    V2 --> B["PC 2: its own changes,<br/>gone at the next start"]
    V2 --> C["The PC you use for updates:<br/>kept, and saved as version 3"]
```

The Windows image is never copied and never changed while PCs run. Each PC reads the shared versions and writes only to a layer of its own. PCs see all of this as an ordinary disk, through a standard called iSCSI, which Windows and iPXE both know.

### What runs on the server

| Part | Job | Port |
|---|---|---|
| Boot-Anything, in Python without extra packages | Website, menu, downloads, dashboard | TCP 8080 |
| dnsmasq | Answers PCs that ask for something to start, and sends them iPXE | UDP 67, 69, 4011 |
| Boot-Anything's disk server | Windows desktops and the game disk | TCP 3260, only with desktops |
| Samba | Microsoft's setup files | TCP 4450, only with Windows |

[How it works](docs/how-it-works.md) goes into detail: each part of the code, how a PC is followed, and how to add a system.

## What you can start

| Section | Systems | Loads from |
|---|---|---|
| **Desktops** | [Your own Windows 11](docs/desktops.md), shared by many PCs | Your server |
| **Run** | Ubuntu 26.04, Debian desktop, Alpine Linux | Your server |
| **Install** | Ubuntu Server, Debian, Fedora, Arch Linux, openSUSE, and many more through [netboot.xyz](https://netboot.xyz) | The internet; Arch starts from your server |
| **Install** | [Windows 11](docs/windows.md), from Microsoft's ISO | Your server |
| **Repair** | Memtest86+, SystemRescue, GParted, Clonezilla, Ubuntu 24.04 | Your server |
| **Games** | Sundown Rally, LAN Lounge, Doom, Game Boy | Your server |
| **Your own** | Any Linux with a kernel and an initrd on a web server | Wherever you keep it |

Systems under **Run** and **Repair** work in memory and install nothing. Repair tools can still change disks when you tell them to, and installers can erase them.

Every Linux system and tool that is stored on your server comes from its own project and must match the published checksum. Windows comes straight from Microsoft.

## What has been tested

Boot-Anything is young. This is what has been seen working, and what still needs people with the right hardware:

| | In virtual PCs | On real PCs |
|---|---|---|
| Menu, Ubuntu and the games | Yes | Yes, on a Lenovo Yoga 9 14IAP7 (82LU) |
| Memory test | Yes | Not yet |
| Windows 11 setup, and desktops with the game disk on two PCs at once | Yes | Not yet |
| Automatic installs | Debian. Ubuntu and Fedora only have tests of their answer files | Not yet |
| Secure Boot, with the official files and with an own key | Yes | Not yet |
| Wi-Fi | Ubuntu, with a simulated Wi-Fi card | Not yet |

Did it work on yours, or not? [Tell me](https://github.com/leopck/Boot-Anything/issues), with the model of the PC.

## When a PC does not start

| What you see | What to do |
|---|---|
| `Media not present`, or no link lights | Check the cable and use a LAN port on the router |
| `PXE-E16: No valid offer received` | Check that the dashboard says **Ready for computers**, and choose IPv4, not IPv6 |
| `Blocked by the current security policy` | Turn off Secure Boot, or [let Boot-Anything work with it](docs/secure-boot.md) |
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
| Find out why something does not work | [Troubleshooting](docs/troubleshooting.md) |
| Understand or change the code | [How it works](docs/how-it-works.md) |

## Security

Boot-Anything is made for networks that you trust. Ask before you use it at work.

- **The setup link gives full control.** Keep it private. Everything on the website needs it.
- **The files for starting PCs are open to your whole network,** because a PC that is starting cannot sign in. They include the Ubuntu password you chose, so use one you use nowhere else.
- **Windows setup files are shared** only while Windows is in the menu or an image is being prepared. The share also takes short reports from the setup, so someone on your network could write to that folder.
- **Desktops travel over the network without encryption.** A PC gets its disks only when it asks from its own network address.
- **Serial numbers** of your PCs travel over your network at every start.
- **Internet links** open only what a distant PC needs, never the website. Whoever has a link sees the Ubuntu password.
- **On another network, Boot-Anything stops** and asks first, so a laptop that serves at home never answers PCs in an office.

## Questions

<details>
<summary><b>Does it change my PC's disk?</b></summary>

Not by itself. Live systems, repair tools and desktops run without the PC's disk. An installer changes it after you confirm, and an automatic install only on PCs that match a rule you turned on.
</details>

<details>
<summary><b>Does the PC need an internet connection?</b></summary>

Not for what is stored on your server: desktops, Ubuntu, the Debian desktop, repair tools, Windows setup and games. Alpine Linux and the Linux installers load from the internet.
</details>

<details>
<summary><b>What kind of server do I need?</b></summary>

For live systems and installers, almost anything works, including a Raspberry Pi with a 64-bit system. For Windows desktops, use an SSD and a cable of 1 Gb/s or better. The PCs themselves need an Intel or AMD 64-bit processor.
</details>

<details>
<summary><b>Can I add Pokemon or other games that I own?</b></summary>

Yes, as `.gb` files in `data/games/gameboy` on the server, if they are for the original Game Boy. Boot-Anything does not come with commercial games and does not link to them.
</details>

<details>
<summary><b>Can I put it into my network card or BIOS?</b></summary>

That is rarely possible and can break a PC. [Adding it to the PC's own disk](docs/usb-and-internet.md#add-boot-anything-to-the-pcs-own-disk) gives the same result safely.
</details>

<details>
<summary><b>Do I need Windows licenses?</b></summary>

Yes, one for every PC that runs Windows, also from the server.
</details>

<details>
<summary><b>Where is everything stored, and how do I update?</b></summary>

Settings, systems and images are in the `data` folder. Back it up, or delete it to start over. To update Boot-Anything, run `git pull`, then `docker compose up -d --build` or `./start.sh`.
</details>

## Options

| Option | Environment variable | Default |
|---|---|---|
| `--port` | `BOOT_ANYTHING_PORT` | `8080` |
| `--data` | `BOOT_ANYTHING_DATA` | `data` |
| | `BOOT_ANYTHING_KEY`, to choose the key in the setup link | A random one |

## Development

| Folder | What is in it |
|---|---|
| [`bootanything/`](bootanything) | The server and its website: Python without packages, and plain JavaScript |
| [`ipxe/`](ipxe) | The graphical menu and the hardware report, as a patch for [iPXE](https://ipxe.org) |
| [`apps/`](apps) | The games, and the small platform that runs them on UEFI |
| [`linux/`](linux) | The one-file Linux for Wi-Fi |
| [`tests/`](tests) | Fast tests, and one that starts a virtual PC through the Docker image |

```bash
python3 -m unittest discover tests                 # fast tests
docker build -t boot-anything . && sudo tests/boot.sh   # starts a virtual PC, on Linux
ipxe/build.sh    # rebuilds the boot menu's iPXE
apps/build.sh    # rebuilds the games
linux/build.py   # builds the Linux for Wi-Fi
```

## License

[GPL-2.0-or-later](LICENSE), like iPXE. [Doom](apps/README.md) and the Game Boy build on other projects with licenses of their own, and the [pictures of their games](bootanything/boot/README.md) belong to those projects. The [Figtree](ipxe/fonts/Figtree-OFL.txt) and [JetBrains Mono](ipxe/fonts/JetBrainsMono-OFL.txt) fonts use the SIL Open Font License. Logos are from [Simple Icons](https://simpleicons.org) and belong to their owners. Boot-Anything is not affiliated with the projects it starts.
