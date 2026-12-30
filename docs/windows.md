# Install Windows 11 from the network

Boot-Anything starts Microsoft's own Windows setup over the network. No USB stick is needed.

## What you need

- **A computer that Windows 11 supports,** with a network cable. Microsoft's setup checks this.
- **About 20 GB of free space** on the Boot-Anything server while it prepares Windows, and 9 GB afterwards.
- **Samba and 7-Zip on the server.** The Docker image has both. Without Docker:

  ```bash
  brew install samba            # macOS
  sudo apt install samba 7zip   # Debian or Ubuntu
  ```

- **A Windows license.** You can install without a product key and activate later.

## Prepare it once

1. In Boot-Anything, open **Settings**, choose **Windows 11** under **Install**, and save.
2. Follow the steps next to Windows 11 on the dashboard. You copy a download link from [Microsoft's page](https://www.microsoft.com/software-download/windows11) and paste it, and Boot-Anything does the rest.

If you already have the ISO file, put it in `data/iso` on the server and press **Use this file**.

Only Microsoft may give out Windows, so Boot-Anything cannot download it for you. It accepts links from `microsoft.com` only, over an encrypted connection.

## Install it

> [!WARNING]
> Installing Windows deletes what is on the disk you choose. Copy your files somewhere else first.

1. Start the computer from the network and choose **Install**, then **Windows 11**.
2. Wait for the setup window. A black window called Boot-Anything stays open behind it. That is normal.
3. Follow Microsoft's setup.
4. When the computer restarts, let it start from its own disk. If the Boot-Anything menu appears again, choose **Power**, then **Start from disk**.

You can turn Secure Boot on again afterwards.

## The setup shows no disk

Many laptops with an Intel processor of the 11th generation or newer hide their disk behind Intel's storage controller, called VMD or RST, and Windows has no driver for it. There are two ways around it:

- **Add the driver.** Get the Intel RST or VMD storage driver for your model from the computer maker, and unpack it. Copy the folder with the `.inf` files to `data/drivers` on the server, and start the setup again. Boot-Anything loads every driver in that folder, and asks the setup to add them to the new Windows.
- **Turn VMD off** in the BIOS settings, where it is often under Storage or Advanced. A Windows that is already installed may not start after that, so do this only if you are replacing it.

## The setup cannot reach Boot-Anything

The black window says so, and lists the computer's network addresses.

- **No address is listed:** Windows has no driver for the network adapter. Most built-in and USB adapters work without one. Try another adapter.
- **An address is listed:** allow TCP port 4450 through the server's firewall. With `ufw`: `sudo ufw allow 4450/tcp`. On a Mac, click **Allow** when macOS asks about `samba-dot-org-smbd`.

## How it works

iPXE loads [wimboot](https://ipxe.org/wimboot), which starts the small Windows from Microsoft's ISO. Boot-Anything adds a script that connects it to a read-only file share and starts `setup.exe` from there. The share has its own account with a random password, because Windows 11 refuses shares without one. It uses port 4450 to stay out of the way of other file sharing on the server.

Like the other boot files, that script is readable by your whole network, and it contains the password of the share. The share holds only Microsoft's setup files and the drivers you added.
