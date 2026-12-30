# Look after many computers

Three tools for a room full of PCs:

- **Hardware check.** Every time a PC opens the menu, the dashboard learns what is inside it and warns when something changed since the last start.
- **Wake and start once.** Turn a PC on from the dashboard, and choose what it starts the next time, once.
- **Automatic installs.** Rules that install Ubuntu, Debian or Fedora on matching PCs without anybody at the keyboard.

## Hardware check

<img src="images/hardware.png" width="620" alt="The dashboard warns that a memory module is missing, shown with example data">

When a UEFI PC opens the menu, Boot-Anything's iPXE reads what the firmware knows and sends it to the server. The dashboard then shows:

| Part | What you see |
|---|---|
| The PC | Maker, model, serial number, board, BIOS version and date |
| Processor | Model, cores and threads |
| Memory | Each module: slot, size, type, speed, maker, part number and serial number |
| Disks | Model, serial number, size, whether it is empty, and its health where the disk tells |
| Network | Each adapter: network address, PCI ID, and whether a cable is plugged in |

Health comes from the disk itself. NVMe disks report wear, spare blocks, temperature, power-on hours and damaged areas. SATA disks say whether SMART expects them to fail. USB disks and RAID volumes show only their size.

It warns when, since the start before:

- a memory module is missing, or there is less memory,
- a disk is gone,
- a disk reports that it is failing, or found new damaged areas,
- the processor changed,
- the network adapter turned up in another PC, such as a USB adapter that moved.

It also notes added modules and disks, and BIOS updates.

### What it does and does not do

- It only reads. It asks disks for their name and health, and reads the first 64 kB to tell an empty disk from one with partitions. It never writes to a disk.
- It takes a fraction of a second. If the firmware is slow, it stops asking disks after one second and lists only their sizes.
- It needs UEFI and Boot-Anything's own iPXE. Older BIOS PCs show maker, model, processor and memory size, as before.
- If the BIOS has **Fast Boot** turned on, the firmware may not start the disks before a network start. The dashboard then says that it found no disks. Turn Fast Boot off to see them.
- Only the latest report of each PC is kept, in `data/hardware/`.

The report travels over your network like all boot files, and contains serial numbers. Boot-Anything takes a report only from the PC whose network address it names.

## Wake a PC

**Wake** on a PC in the dashboard sends a wake-on-LAN packet through the network that Boot-Anything serves. This works on macOS, on Linux and in Docker with host networking, without administrator rights.

The PC must be ready for it:

1. **In the BIOS settings**, turn on *Wake on LAN*. Its name varies: *Power On by PCI-E*, *Resume by LAN*, *Wake on PME*. Turn off *ErP*, *EuP* or *Deep Sleep*, which cut the power to the network adapter.
2. **In the boot order**, put network boot (*PXE*, *IPv4*) first. Otherwise the PC wakes up and starts Windows or Linux from its disk, and Boot-Anything never sees it. With network boot first, choose **Start from disk** as what the menu does by itself under **Settings**, so that daily use stays the same.
3. **In Windows**, open Device Manager, then the network adapter, then:
   - *Power Management*: tick *Allow this device to wake the computer* and *Only allow a magic packet to wake the computer*.
   - *Advanced*: set *Wake on Magic Packet* to *Enabled*.
   - Turn off *Fast startup*: Control Panel, Power Options, *Choose what the power buttons do*. With it on, many adapters do not listen after Windows shuts down.
4. **In Linux**, turn it on with `sudo ethtool -s eth0 wol g`. NetworkManager keeps it: `nmcli connection modify NAME 802-3-ethernet.wake-on-lan magic`.

Wake-on-LAN needs a network cable, and the PC must be on the same network as Boot-Anything; routers do not pass it on. Laptops often wake only on mains power, and some only from sleep.

## Start once

**Start once** on a PC in the dashboard chooses what it starts the next time it opens the menu: a system from the menu, an image, or its own disk. Tick **Wake it now** to turn it on at the same time.

The menu then counts down for 10 seconds with that entry selected. Any key stops the countdown, and the menu stays open as usual.

A start once is **used** the moment Boot-Anything sends the PC the menu with the countdown. After that, the PC gets the normal menu, whatever happened: whether the system started, somebody pressed a key, or the PC lost power. That is why it can never become a loop, for example when the system restarts the PC, or when the disk does not start and the PC falls back to network boot.

If the PC does not start within a day, the start once ends by itself, so that it cannot surprise anybody weeks later. It comes before any automatic install.

## Automatic installs

A rule installs Ubuntu Server, Debian or Fedora on matching PCs, unattended. Rules are under **Automatic installs** in the dashboard.

> [!WARNING]
> An automatic install **erases a disk**. Read this section before you turn a rule on.

### A rule

| Field | Meaning |
|---|---|
| Matches | Maker, model, serial number and network address of the PC. `*` stands for any text, `?` for one character, and capitals do not matter. A rule must name at least one of them. |
| System | Ubuntu Server, Debian or Fedora, started from the internet |
| Disk | Which disk to erase: **the only internal disk**, **the largest**, **the smallest**, or **the one with this serial number**. USB disks never count. |
| Also erase PCs that are not empty | Off by default. See below. |
| Language, keyboard, time zone | Such as `en_US`, `us` and `Europe/London` |
| User and password | The user can use `sudo`. There is no root password. |
| SSH keys | Public keys for logging in to the user |
| Packages | Added to a small system with an SSH server |

When several rules match a PC, the first one wins. You can change the order.

### What keeps it safe

- **A rule is off until you turn it on.** Changing a rule turns it off again.
- **The menu says what it erases.** It shows the disk by name, size and serial number, and counts down for 30 seconds. Any key stops it.
- **The disk is picked by the stated rule.** If that is not clear, such as two disks of the same size with *the largest*, nothing is installed.
- **PCs that are not empty are left alone.** A disk counts as empty when it has no partitions and only zeros at its start. If any internal disk of the PC is not empty, nothing is installed, unless the rule says *Also erase PCs that are not empty*. Even then, only the chosen disk is erased.
- **Both checks run twice.** First on the hardware report, before the menu offers the install. Then again in the installer, before it writes anything. The second check counts, because it sees the disks as Linux sees them, and it is the only one for PCs without a hardware report, such as older BIOS PCs. If it refuses, the installer stops with an error on the screen, and the dashboard shows why.
- **Once per PC.** The install counts as started when the installer asks for its answers. From then on the PC gets the normal menu, so the installed system can restart from the network without being installed again. **Reset** on the dashboard allows another install. An install that was offered twice and never started, because somebody stopped the countdown, is not offered again either.

### Answer files

Boot-Anything writes the installer's answers from the rule:

| System | Answers | Where the check runs |
|---|---|---|
| Ubuntu Server | cloud-init `autoinstall` | `early-commands` |
| Debian | preseed | `partman/early_command`, just before partitioning |
| Fedora | kickstart | `%pre` |

Like all boot files, the answers can be read by every computer on your network while the install runs. They contain the password only as a salted SHA-512 hash, never the password itself. Use a password that you use nowhere else, and prefer SSH keys.

### Windows

Automatic installs do not cover Windows. Its unattended setup needs an answer file inside the setup image. To put the same Windows on many PCs, use an image under **Desktops**.

## For developers

| Part | File |
|---|---|
| The `hardware` command in iPXE | [`ipxe/hardware.c`](../ipxe/hardware.c), with UEFI definitions in [`ipxe/hardware.h`](../ipxe/hardware.h) |
| Reading, checking, keeping and comparing reports | [`bootanything/hardware.py`](../bootanything/hardware.py) |
| Wake-on-LAN | [`bootanything/wake.py`](../bootanything/wake.py) |
| Start once | [`bootanything/rules.py`](../bootanything/rules.py) |
| Rules, answer files and the installer's check | [`bootanything/autoinstall.py`](../bootanything/autoinstall.py) |

The `hardware` command posts one form field, `report`, to `/boot/from/MAC/hardware`. The report is text, one record per line, and `bootanything/hardware.py` describes its format. The server refuses a report that is too large, has unknown values or does not end with `end`. A newer iPXE may add records; older servers skip them.

The installer reports back with `/boot/from/MAC/autoinstall/status?state=done` or `?state=refused&reason=...`. Anybody on the network can call it, but it can only stop an install, never start one.
