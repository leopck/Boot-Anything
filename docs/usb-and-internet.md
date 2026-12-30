# Start Boot-Anything from a USB stick, the PC's own disk, or the internet

Network boot needs a PC whose firmware can start from the network, and a Boot-Anything server on the same network. When one of those is missing, you can still reach Boot-Anything's menu:

- From a USB stick, for PCs that cannot start from the network, or where network boot is turned off.
- From the PC's own disk, so that it shows Boot-Anything in its boot menu without a stick.
- Over the internet, from a PC somewhere else, through a link that only works for that place and that you can take back.

All three need a UEFI PC with Secure Boot turned off, and a network cable. PCs cannot reach Boot-Anything over Wi-Fi this way.

## Start from a web address on your network

Choose **PCs open a web address** in the first setup step if you cannot run dnsmasq, already have a boot server, or just want to use sticks. The router still gives PCs their addresses. Boot-Anything needs no administrator password and opens no DHCP or TFTP ports. Use this only on a trusted network: HTTP does not protect the files from changes on the way.

Run `./start.sh` without installing dnsmasq. With Docker on Linux, remove `cap_add:` and the `- NET_ADMIN` line under it from `compose.yaml`, then run `docker compose up -d --build`. Keep `network_mode: host` so Boot-Anything sees the server's address. Restore the two lines before switching back to **Answer PCs by itself**.

1. Connect the PC by cable. Turn off Secure Boot. If Windows uses BitLocker, have the recovery key ready before changing this.
2. In the PC's firmware setup, look for **HTTP Boot** and a field called **URI**. Type the complete address from the dashboard, for example `http://192.168.1.20:8080/boot/ipxe.efi`. Save it and choose **HTTP Boot (IPv4)** in the boot menu.
3. The PC loads iPXE, then `autoexec.ipxe` from the same folder, then the graphical menu. Only some UEFI PCs let you type an address. If yours does not, use a stick or a router that can send the address.

**On a router or DHCP server:** match PCs whose vendor class (option 60) starts with `HTTPClient`. Reply with vendor class `HTTPClient` and the full address above as the boot file name (option 67). Do not give that address to every PC or to iPXE itself. Ordinary PXE firmware expects a TFTP file instead.

Reserve the server's address on the router. If it changes, update the URI and make a new stick. Allow TCP port 8080 (or the port you chose) through the server's firewall. **Ready** means the website answers at its address on the chosen network. It cannot tell whether the PC's firmware supports HTTP Boot or the firewall lets that PC through.

Tested with a virtual PC (QEMU, Debian OVMF 2026.11): the address alone opened the graphical menu. In a separate test, a Linux container running as an ordinary user without `NET_ADMIN` served iPXE, its script and the menu.

## Make a USB stick

1. On the dashboard, under **No network boot?**, press **Download the stick**. You get a 64 MB file called `boot-anything-this-network.img`.
2. Write it to a stick with [balenaEtcher](https://etcher.balena.io), Raspberry Pi Imager, or on Linux `sudo dd if=boot-anything-this-network.img of=/dev/sdX bs=4M conv=fsync`. This erases the stick.
3. Plug the stick into the PC, turn it on, open its boot menu (often F12) and choose the USB stick. If the PC shows two entries for the stick, choose the one that says UEFI.

The stick holds two files on a small FAT partition, which Windows, macOS and Linux can all open:

| File | What it is |
|---|---|
| `EFI/BOOT/BOOTX64.EFI` | iPXE with Boot-Anything's graphical menu and its own network drivers |
| `EFI/BOOT/autoexec.ipxe` | A short script that finds the Boot-Anything server |

With **Answer PCs by itself**, the stick first asks who answers network boot. If Boot-Anything answers, the stick uses whatever address the server has today. If nobody answers, the stick tries the addresses written on it in order. With **PCs open a web address**, the stick goes straight to the saved address.

### Which network adapters work

iPXE on the stick brings its own drivers for most wired Intel, Realtek and Broadcom adapters, and for many USB network adapters. For other adapters it uses the PC's own driver, if the firmware has loaded one. Tested in a virtual PC: an Intel adapter with no network boot at all in the firmware worked; iPXE builds without their own drivers (`snponly.efi`, `snp.efi`) found no network there, which is why the stick uses the full build.

### Older BIOS PCs

They are not supported. A BIOS stick would need a second boot loader and a second iPXE build without the graphical menu. On a BIOS PC, the stick shows "This Boot-Anything stick needs a UEFI computer" and moves on to the next boot device when you press a key. BIOS PCs can still use network boot.

## Add Boot-Anything to the PC's own disk

Every UEFI PC has a small EFI system partition, where Windows and Linux keep their boot loaders. You can put Boot-Anything's two files in a folder of their own there, and add an entry for them to the PC's boot menu. Nothing that is already there changes, and the PC still starts as before unless you choose Boot-Anything.

Before you start:

- Turn off Secure Boot. Boot-Anything's iPXE is not signed by Microsoft.
- If Windows uses BitLocker, turning off Secure Boot makes it ask for the recovery key at the next start. Look up the key first at <https://aka.ms/myrecoverykey>, or suspend BitLocker for one restart with `manage-bde -protectors -disable C: -RebootCount 1`.
- Never copy anything into `EFI/Boot` or `EFI/Microsoft` on the disk, and never change the `{bootmgr}` entry. Those are how the PC starts its own system.

### Linux

```bash
# Where the EFI system partition is, for example /dev/nvme0n1p1 on /boot/efi
findmnt /boot/efi

# Copy the two files from the stick (here mounted at /media/BOOT-ANY)
sudo mkdir /boot/efi/EFI/Boot-Anything
sudo cp /media/BOOT-ANY/EFI/BOOT/BOOTX64.EFI /media/BOOT-ANY/EFI/BOOT/autoexec.ipxe /boot/efi/EFI/Boot-Anything/

# Add a boot entry without making it the first one; use the disk and partition number from findmnt
sudo efibootmgr --create-only --disk /dev/nvme0n1 --part 1 --label Boot-Anything --loader '\EFI\Boot-Anything\BOOTX64.EFI'
```

`efibootmgr` lists the new entry, for example `Boot0005* Boot-Anything`. Choose it in the PC's boot menu, or start it once at the next restart with `sudo efibootmgr --bootnext 0005`.

To remove it again:

```bash
sudo efibootmgr --bootnum 0005 --delete-bootnum
sudo rm -r /boot/efi/EFI/Boot-Anything
```

### Windows

Open a command prompt as administrator. Here the stick is drive `E:`, and `S:` is a free drive letter.

```bat
mountvol S: /S
mkdir S:\EFI\Boot-Anything
copy E:\EFI\BOOT\BOOTX64.EFI S:\EFI\Boot-Anything\
copy E:\EFI\BOOT\autoexec.ipxe S:\EFI\Boot-Anything\
bcdedit /copy {bootmgr} /d "Boot-Anything"
```

The last command prints an ID in braces, such as `{0c6f1f4a-...}`. Use it in place of `{ID}`:

```bat
bcdedit /set {ID} path \EFI\Boot-Anything\BOOTX64.EFI
bcdedit /set {fwbootmgr} displayorder {ID} /addlast
mountvol S: /D
```

Boot-Anything is now the last entry in the PC's boot menu. To start it once at the next restart: `bcdedit /set {fwbootmgr} bootsequence {ID}`.

To remove it again:

```bat
bcdedit /delete {ID}
mountvol S: /S
rmdir /s /q S:\EFI\Boot-Anything
mountvol S: /D
```

When you choose **Start from disk** in Boot-Anything's menu, the PC goes on to its next boot entry, usually Windows.

## Can it live on the network card itself?

Rarely, and it is not worth the risk. The PC's own disk, as above, gives the same result.

- **Wi-Fi cards:** no. PC firmware does not start anything from them.
- **Built-in network ports,** in laptops and on most mainboards: their boot program is part of the
  BIOS. Changing it means changing the BIOS, which can leave a PC that does not turn on any more,
  and many PCs refuse a changed BIOS.
- **Separate network cards:** some have a flash chip for this, for example many from Intel. The
  iPXE project explains [how to write iPXE to them](https://ipxe.org/howto/romburning). With Secure
  Boot on, the PC ignores such a program unless it is signed.

## Reach Boot-Anything over the internet

The files under `/boot/` on your Boot-Anything server are open to everybody on your network, because a PC that is starting cannot sign in. They contain the Ubuntu password and the password of the Windows file share. They must never be put on the internet as they are.

Instead, Boot-Anything makes a link for each place or stick, such as `https://boot-anything.example.ts.net/remote/CoG-7Do…/boot`. The long random part is the key. Behind a link there is only:

| Offered | Left out |
|---|---|
| The menu, with its background | The setup website and everything under `/boot/` |
| Memtest86+ and Ubuntu from your server | Windows setup and its file share |
| Installers and netboot.xyz, which load from the internet anyway | Network disks (Desktops) |
| Ubuntu's settings, with the password you chose | Systems of your own, which often live on your network |
| iPXE and its start script, for firmware HTTPS Boot | Other stored systems, until somebody has seen them start over HTTPS |

Remove a link on the website, and every PC that uses it is refused from its next request on. A refused stick shows `Not found` and then starts from its disk.

Treat a link like a house key. Whoever has it can start these systems and read the Ubuntu password in the menu. It also shows on the PC's screen while files load. Make one link per place or stick, so that you can take one back without changing the others.

Boot-Anything speaks plain HTTP. A TLS proxy in front of it adds HTTPS, and must forward `/remote/` and nothing else. As a second safeguard, Boot-Anything refuses everything except `/remote/` when a request arrives through a proxy: it recognises the `X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `CF-Connecting-IP` and `Tailscale-Funnel-Request` headers.

### Which certificates iPXE accepts

iPXE checks the server's certificate itself, so a PC elsewhere knows that it talks to your Boot-Anything. Tested with the iPXE that Boot-Anything ships:

| What | Result |
|---|---|
| TLS 1.3, against Caddy 2.11 | Works, with TLS_AES_128_GCM_SHA256 |
| TLS 1.2 only, against Caddy 2.11 | Works, with ECDHE-ECDSA-AES128-GCM-SHA256 |
| Let's Encrypt, ECDSA (YE1, YE2, Root YE, ISRG Root X2), as Tailscale, Caddy and GitHub use | Works |
| Let's Encrypt, RSA (YR1, YR2, Root YR, ISRG Root X1), as releases.ubuntu.com uses | Works |
| Google Trust Services (Cloudflare) and Amazon (netboot.xyz) | Works |
| A certificate from your own certificate authority | Refused (`Permission denied`), unless iPXE is built to trust it |

iPXE trusts one root of its own. For public certificates it downloads a cross-signed copy of the certificate authority's root from `http://ca.ipxe.org` during each start. That download is plain HTTP, which is fine because iPXE checks its signature. So a PC elsewhere needs to reach both your server and ca.ipxe.org.

iPXE also checks the certificate's dates against the PC's clock, with half a day to spare. A PC whose clock is far off is refused.

### Ways to add HTTPS

| | Tailscale Funnel | Caddy with your own domain | Cloudflare Tunnel | Your own certificate in iPXE |
|---|---|---|---|---|
| Change on your router | None | Forward ports 80 and 443 | None | Forward one port |
| Domain name | Comes with it (`*.ts.net`) | Yours, often with dynamic DNS | Yours, on Cloudflare | None, or dynamic DNS |
| Works behind carrier-grade NAT | Yes | No | Yes | No |
| iPXE verifies the certificate | Yes | Yes | Yes | Only with a custom iPXE build |
| Ubuntu loads its settings | Yes | Yes | Yes | No, see below |
| Who can read the traffic | Only your server | Only your server | Cloudflare | Only your server |
| Cost | Free personal plan | A domain name | A domain name | None |

Tailscale Funnel is the recommended way. It needs no change on the router and no domain, works when your internet provider gives you no public address, and the TLS connection ends on your own server. Ubuntu's 580 MB travel through Tailscale's relays, which can be slow.

Cloudflare Tunnel also gives a certificate that iPXE accepts, but Cloudflare decrypts the traffic, and its bot checks may block iPXE. It has not been tried with Boot-Anything.

Your own certificate authority means building iPXE yourself with `make bin-x86_64-efi/ipxe.efi TRUST=your-ca.crt,ipxe-root.crt` (keep the iPXE root, from <http://ca.ipxe.org/ca.crt>, so that installers from the internet still work). Ubuntu's kernel and squashfs then load: start Boot-Anything with `SSL_CERT_FILE` pointing at a list of certificate authorities that includes yours, and Boot-Anything hands that list to Ubuntu's initrd. But Ubuntu's cloud-init, which sets the password, does not trust your authority, so nobody can log in. Use this only if you know why you need it.

### Set up Tailscale Funnel

1. Install Tailscale on the Boot-Anything server and sign in: on a Mac from <https://tailscale.com/download>, on Linux with `curl -fsSL https://tailscale.com/install.sh | sh` and then `sudo tailscale up`. With Docker, install it on the host.
2. Share Boot-Anything's `/remote/` path, and only that:

   ```bash
   tailscale funnel --bg --set-path=/remote http://127.0.0.1:8080/remote
   ```

   The first time, Tailscale asks you to turn on HTTPS certificates and Funnel in its admin console, and prints a link for that. It then shows the address, such as `https://boot-anything.tail1234.ts.net/remote`. Use your Boot-Anything port in place of 8080.
3. Check that nothing else is shared. This should print `404`:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://boot-anything.tail1234.ts.net/
   ```

4. On the Boot-Anything website, open **Internet**, enter `https://boot-anything.tail1234.ts.net` as this server's address, and add a link for each place or stick. Each link has a **Make a USB stick** button.
5. Check a link from any computer. This should print `200`:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://boot-anything.tail1234.ts.net/remote/TOKEN/boot/menu.png
   ```

To stop sharing completely: `tailscale funnel --set-path=/remote off`.

The name `boot-anything.tail1234.ts.net` becomes public, because every certificate is listed in public logs. That is fine: without a link's token, the server answers nothing.

### Set up Caddy with your own domain

Point a name such as `boot-anything.example.org` at your home, forward ports 80 and 443 on the router to the Boot-Anything server, and use this Caddyfile:

```
boot-anything.example.org {
	handle /remote/* {
		reverse_proxy 127.0.0.1:8080
	}
	handle {
		respond 404
	}
}
```

Caddy gets a Let's Encrypt certificate by itself. Do not add a `log` directive: it would write every link's token to disk. Then enter `https://boot-anything.example.org` on the website, as in step 4 above.

## UEFI HTTPS Boot from the firmware

Many newer PCs can download a boot file over HTTPS themselves, without a stick. Every link serves iPXE for this at `https://ADDRESS/remote/TOKEN/boot/ipxe.efi`. iPXE then loads `autoexec.ipxe` from the same place, and opens the menu over the same link.

What works, tested with QEMU's UEFI firmware (OVMF): the firmware downloads `ipxe.efi` over HTTPS, iPXE finds its script next to it, and the menu opens. Without the certificate authority in the firmware, the firmware refuses with `TLS session connection failed`.

What to expect on real PCs:

- You type the URL in the firmware setup. Some business PCs have a field for it; many home PCs have none. A home router cannot hand out the URL, because that needs a DHCP option that routers do not send.
- The firmware has its own list of trusted certificate authorities, often empty. You add the authority's root certificate in the firmware setup, for Let's Encrypt the ISRG Root X1 and X2 files from <https://letsencrypt.org/certificates/>.
- Firmware built from recent EDK II [rejects RSA keys shorter than 3072 bits](https://blog.yadutaf.fr/2026/06/12/introduction-to-uefi-https-boot-qemu-ovmf/). Caddy's certificates use ECDSA keys, which pass.
- Secure Boot must be off, as for the stick.
- Plain HTTP Boot over the internet is never safe: anybody on the way could change the files, and read the link.

Once iPXE runs, it checks every further certificate itself, as described above.

## When something does not work

| What the PC shows | What to do |
|---|---|
| `This computer got no network address` | Connect a network cable. If the adapter is new or unusual, try a USB network adapter. |
| `Connection timed out` for every address | Check that the Boot-Anything server is on. For a stick on your network, check that network boot is not paused. |
| `Permission denied (https://ipxe.org/0216eb8f)` | iPXE does not trust the certificate. Check the PC's clock, and that the proxy uses a public certificate. |
| `Not found (https://ipxe.org/2d0c618e)` | The link was removed, or the address is wrong. Make a new stick from the website. |
| The PC skips the stick | Turn off Secure Boot, and choose the UEFI entry for the stick in the boot menu. |
