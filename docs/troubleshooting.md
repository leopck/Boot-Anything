# Troubleshooting

Start with the dashboard. It shows the last step each computer reached, and a hint if it stopped there.

## The dashboard says "Computers cannot start yet"

| Message | What to do |
|---|---|
| Another program already uses the network boot ports | Stop the other DHCP, TFTP or PXE server on this machine. `sudo ss -lunp` on Linux, or `sudo lsof -nP -iUDP:67 -iUDP:69` on macOS, names it. |
| A VPN redirects this network | Disconnect the VPN, or allow access to the local network in its settings. |
| Network boot needs administrator rights | Run `./start.sh` in a terminal window and type your password there. |
| This server's network connection is down | Check the cable or Wi-Fi of the server. |

**"Stopped on a different network"** means that the server's router has changed. Boot-Anything never answers on a network that you did not choose. Press **Use this network** if the change is right.

## The computer never appears on the dashboard

1. Check the cable. The network port should have a light on both ends.
2. Choose the **IPv4** network entry. Boot-Anything does not answer IPv6.
3. Check that the computer and the server use the same router. Guest networks and some mesh systems keep devices apart.
4. Allow Boot-Anything through the server's firewall: UDP ports 67, 69 and 4011, and TCP ports 8080 and, for Windows, 4450 and 3260. With `ufw`:

   ```bash
   sudo ufw allow 67,69,4011/udp
   sudo ufw allow 8080,4450,3260/tcp
   ```

   On a Mac, allow incoming connections for `dnsmasq`, `python3` and `samba-dot-org-smbd` when macOS asks. If your company manages the Mac, its firewall may not allow this.

## The computer appears, but the menu does not open

**The most common cause is Secure Boot.** Turn it off in the BIOS settings, or [let Boot-Anything work with it](secure-boot.md). Some computers say `Blocked by the current security policy`, others return to their boot menu without a word.

If Secure Boot is off, a firewall may block TCP port 8080 on the server.

## A system loads, then nothing happens

In the boot menu, open **Repair**, then **If a system freezes**, and try these in order:

1. **Safe graphics** uses a basic display driver and prints every startup message.
2. **Compatibility** also turns off power saving and the IOMMU.
3. **Startup check** shows where it stops, without Linux. Press Enter once for red lines, and again for the memory test.

| Startup check | Meaning |
|---|---|
| The memory test appears | The computer starts systems correctly, so the problem is in the system you chose. |
| Text, but no red lines | A problem with the screen mode. |
| Red lines, then nothing | The computer's firmware does not hand over control. Update its BIOS, or try another network adapter. |

**Ubuntu without internet access** pauses for about two minutes at `Wait for Network to be Online`, and then continues.

## Windows from a network disk does not start

| What you see | What to do |
|---|---|
| It restarts again and again while the dots turn | Windows does not know this PC's network adapter. Use **Add another kind of computer**, see [Desktops](desktops.md#pcs-of-another-kind). |
| The dashboard says that a Mac's firewall blocks Samba | Allow `samba-dot-org-smbd` in the firewall's options, or use a Linux server. |
| It freezes while somebody works | The connection to the server is gone. Check the cable, and that the server is on. |

## Downloads

- **A download is slow or fails:** systems come from their projects' own servers. Press **Try again**; it continues where it stopped.
- **"Does not match its published checksum":** the file was damaged or changed on the way, and has been deleted. Try again.
- **"The download page has changed":** update Boot-Anything.

## Reporting a problem

Include the computer's model, the last step on the dashboard, a photo of its screen, and the **Network log** from the bottom of the dashboard. The log contains device names and addresses from your network, so read it before you share it.
