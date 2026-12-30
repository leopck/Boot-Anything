# Windows desktops without disks

![Two PCs start the same Windows 11 from the server at the same time](images/windows.gif)

Many PCs can start the same Windows 11 from your server, as in a cyber cafe or a computer lab. Windows runs on each PC with its own processor and graphics card; only the disk is on the server.

- **Every start is fresh.** What somebody changes on a PC is gone at its next start.
- **You change it once.** Install a program on one PC, save, and every PC has it at its next start.
- **Games have a disk of their own.** All PCs see it, and you update it separately.
- **The disks inside the PCs are left alone.** This Windows keeps them switched off.

> [!NOTE]
> This is new. It was tested with virtual PCs; try it with one PC before you rely on it. The parts it uses, network disks (iSCSI) and Microsoft's own setup tools, are what other diskless systems use too.

| On the PC | On the server |
|---|---|
| ![The boot menu with Windows under Desktops](images/desktops-menu.png) | ![The dashboard, with two PCs that run the same Windows](images/dashboard.png) |

## What you need

- **PCs that support Windows 11,** with UEFI and a built-in network port on a cable. USB network adapters are not a good fit: Windows can lose them, and with them its disk, for example when it shuts down.
- **A server that stays on,** with a cable of 1 Gb/s or better and an SSD. When the server stops, every PC that runs from it freezes. It continues if the server is back within about a minute.
- **Space on the server:** about 25 GB for Windows, plus your programs, plus a few GB per running PC for what it changes.
- **Samba and 7-Zip,** as for the [Windows setup](windows.md). The Docker image has both.
- **A Windows license for every PC.** Starting Windows from a server does not change that. Ask Microsoft or your reseller before you use this in a business or school.

## Make the first Windows

1. Add **Windows 11** under **Settings**, and give Boot-Anything Microsoft's ISO as described in [Install Windows 11](windows.md).
2. Start one of the PCs from the network, so that it shows up on the dashboard.
3. Under **Desktops**, open **Add Windows or a game disk**. Choose a name, the edition, the size and that PC. The size is only a limit: the server stores what is really used.
4. Restart the PC and start it from the network. It prepares the disk by itself and restarts, which takes 10 to 30 minutes. The dashboard shows each step.
5. Windows starts and asks its first questions. Go through them, then install the programs that everybody should have.
6. Shut the PC down, and press **Save changes** on the dashboard.

From now on every PC finds this Windows in its boot menu under **Desktops**. To start it without a choice, open **Settings**, then **Preferences**, and choose it under **If nobody presses a key**.

## Add the game disk

Do the same with **Game disk** instead of Windows 11. When a PC starts Windows, the game disk is there as a second disk, with the first free letter, often `D:`. It can take half a minute after the start to appear. Install large programs and games on it from the PC that you chose, shut that PC down and save.

- Launchers such as Steam keep part of their settings on `C:`. Let the same PC change both disks when you install them.
- Players can write to the game disk. Like everything else, that is gone at the next start. Games that save online are not affected.

For films and music, an ordinary shared folder is simpler, because everybody only reads them.

## Change something later

1. Press **Change** next to the image, and choose the PC that you will use.
2. Start that PC from the network. It opens the image by itself. Everybody else keeps the current version.
3. Install, update or configure what you want. You can restart as often as you need.
4. Shut the PC down. Then press **Save changes**, or **Throw changes away**.

PCs that are running stay on their version until they restart. If a new version causes trouble, **Back to version …** removes it. Boot-Anything keeps the last five versions and combines older ones.

## PCs of another kind

Windows needs to know a PC's network adapter before it has its disk. The PC that prepares an image adds its own. PCs with another adapter stop while Windows starts, or restart again and again, and the dashboard says so. For each other kind of PC:

1. Press **Add another kind of computer** next to the image, and choose one of those PCs.
2. Start it from the network. It adds its adapter, and then starts Windows, which sets up the rest of its hardware.
3. Shut it down, and press **Save changes**.

If Windows has no driver for an adapter, unpack the driver from the maker, put the folder with its `.inf` files into `data/drivers` on the server, and try again.

## Good to know

- **All PCs have the same name and the same user.** That is fine for a room full of game PCs, and less so for an office with a domain.
- **Turn automatic updates off in the image,** and update it yourself from time to time. Otherwise every PC downloads the same updates at every start, and forgets them. An update can also replace the driver of the network adapter; if Windows then does not start any more, throw the changes away or go back a version.
- **Anyone at a PC can do what its Windows user may do,** until the next start.
- **Room for changes:** a PC that copies 50 GB to its desktop needs 50 GB on the server until its next start. The dashboard warns when space runs low.
- **Speed:** the server itself reached about 900 MB/s in a test on one computer. With a 1 Gb/s cable, the network is the limit at about 110 MB/s for all PCs together, so a room with many PCs wants a server with 2.5 or 10 Gb/s.

## Safety

- Boot-Anything gives a PC its disks only if the request comes from the network address that belongs to that PC. Somebody on the same network who can fake that address could still get in, so use this on networks that you trust.
- The disks travel over the network without encryption.
- The server listens on TCP port 3260 for the disks, and on 4450 for Microsoft's setup files. Both have to be open in the server's firewall.

## How it works

```mermaid
flowchart BT
    V1["Version 1: Windows"] --> V2["Version 2: with your programs"]
    V2 --> A["PC 1: its own changes,<br/>deleted at the next start"]
    V2 --> B["PC 2: its own changes"]
    V2 --> C["The PC that changes the image:<br/>kept, and saved as version 3"]
```

An image is a stack of layers. Each layer holds only the blocks that differ from the layers below it, so starting a PC and saving a version take no copying. [`layers.py`](../bootanything/layers.py) does this, [`iscsi.py`](../bootanything/iscsi.py) and [`scsi.py`](../bootanything/scsi.py) present the result as a disk on the network, and [`images.py`](../bootanything/images.py) keeps track of versions and PCs.

iPXE attaches the disk and starts Windows from it. Windows learns the address of its disk from iPXE, through a table in memory that it has read for this purpose since Windows Vista (iBFT). It then needs its own network driver at the very beginning. Microsoft's setup arranges that when it installs to a network disk, and [`prepare.py`](../bootanything/prepare.py) does the same steps with Microsoft's tools: it marks network adapters as needed for starting, lets DISM set up the driver, and adds the adapter of the PC.
