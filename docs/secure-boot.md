# Secure Boot

With Secure Boot on, a PC starts only programs that carry a signature it trusts. Most PCs trust
Microsoft's keys and nothing else. Boot-Anything's own iPXE has the graphical menu, so it cannot carry a
signature: a signature covers one exact file, and changing a single byte breaks it.

So there is an option under **Settings**, then **Preferences**, which is off at first. With it,
Boot-Anything starts every UEFI PC with the iPXE that the iPXE project builds and signs, and hands over
to its own iPXE wherever the PC allows it. Without it, turn Secure Boot off on each PC.

```mermaid
flowchart LR
    PC -->|TFTP| Shim["snponly-shim.efi<br/>signed by Microsoft"]
    Shim --> Signed["snponly.efi<br/>signed by the iPXE project"]
    Signed -->|Secure Boot off| Own["Boot-Anything's iPXE<br/>graphical menu"]
    Signed -->|"Secure Boot on, PC trusts<br/>this server's key"| OwnSigned["boot-anything.efi<br/>graphical menu"]
    Signed -->|Secure Boot on| Plain["The same menu<br/>as plain text"]
```

| Secure Boot | What the PC shows |
|---|---|
| Off | The graphical menu, as before. Nothing changes for these PCs. |
| On | The same menu as plain text, with every system that can start with Secure Boot on. |
| On, and the PC trusts this server's key | The graphical menu. See [Your own key](#your-own-key). |

## What the iPXE project publishes

These files come from [ipxe.org](https://ipxe.org/secboot), and Boot-Anything checks each one against
the checksum below before it uses it.

| File | Where it comes from | Signed by | Licence | SHA-256 |
|---|---|---|---|---|
| `snponly-shim.efi` | [ipxe/shim 16.1](https://github.com/ipxe/shim/releases/tag/ipxe-16.1), `ipxe-shimx64.efi` | Microsoft UEFI CA 2011 and Microsoft UEFI CA 2023 | BSD-2-Clause | `5eecca27…2fa6cf` |
| `snponly.efi` | [iPXE 2.0.0](https://github.com/ipxe/ipxe/releases/tag/v2.0.0), `ipxeboot.tar.gz`, `x86_64-sb/snponly.efi` | iPXE Secure Boot CA | GPL-2.0-or-later | `b1e67c3e…7be82a` |
| `mmx64.efi` | ipxe/shim 16.1, MokManager | iPXE Secure Boot CA | BSD-2-Clause | `ccb0c430…aa7b9f` |
| `ubuntu-shimx64.efi` | Ubuntu's image service, `shim-signed` 15.8 | Microsoft UEFI CA 2011 | BSD-2-Clause | as published there |
| `debian-shimx64.efi` | Debian's installer, `bootnetx64.efi` | Microsoft UEFI CA 2011 | BSD-2-Clause | as published there |

The shim is a small loader that Microsoft signs. iPXE's shim trusts the iPXE Secure Boot CA, and
loads `snponly.efi` because its own name is `snponly-shim.efi`. The shim inside `ipxeboot.tar.gz`
carries only Microsoft's 2011 signature, so Boot-Anything takes the newer one with both.

The signed iPXE has everything Boot-Anything's menu uses, apart from the graphical drawing: `console
--picture`, menus, HTTP, iSCSI, `shim` and `sanboot` all work. It leaves out Wi-Fi, NFS and old
hash functions, because the iPXE project may not sign them.

## What starts with Secure Boot on

A Linux kernel starts only through its own distribution's shim. The menu loads it with iPXE's
`shim` command, which does nothing when Secure Boot is off.

| System | With Secure Boot on |
|---|---|
| Ubuntu 26.04, Ubuntu 24.04 | Yes, through Ubuntu's shim. Seen working in a virtual PC. |
| Debian desktop, GParted, Clonezilla | Yes, through Debian's shim: their kernels are signed by Debian. The kernel through that shim was seen starting in a virtual PC. |
| Ubuntu Server, Debian, Fedora, openSUSE installers | Yes, through the shim on the distribution's own server. Fedora's and Debian's were seen starting in a virtual PC. |
| Windows 11 setup | Yes: Microsoft signs `wimboot` and Windows. |
| Memory test | Only after you enroll the [Memtest86+ certificate](https://www.memtest.org/), which Microsoft has not signed yet. |
| Arch Linux, SystemRescue, Alpine Linux, netboot.xyz | No. They are not signed. Turn Secure Boot off for them. |

## When a PC still refuses

- **Some PCs do not trust Microsoft's certificate for other companies' programs.** Windows 11
  PCs sold as "Secured-core" often come like that. Every shim is signed with that certificate, so
  the PC refuses the very first file: it shows `Access Denied` or `Security Violation`, or just
  moves on to its next boot device, and the dashboard sees it fetch `snponly-shim.efi` and nothing
  after. In the firmware settings, turn on the option called *Allow Microsoft 3rd Party UEFI CA*
  or similar, or turn Secure Boot off.
- **Some new PCs trust only Microsoft's 2023 certificate.** iPXE's shim has both signatures and
  starts there. Ubuntu's and Debian's shims have only the 2011 one so far, so their systems do not
  start on those PCs.
- **Secure Boot checks programs, not data.** The menu, the initrds, the kernel options and the
  systems' files come over plain HTTP, unchecked, as without Secure Boot.

## Your own key

To see the graphical menu with Secure Boot on, a PC has to trust a key that only your server has.
You enroll it once per PC. Boot-Anything makes the key on your server; it never leaves the server, and
it is not in this repository.

```bash
python3 -c 'from pathlib import Path; from bootanything import secureboot; secureboot.create_key(Path("data/secureboot/key"))'
```

The private key is `data/secureboot/key/boot-anything-key.pem`, readable only by the user that runs
Boot-Anything. The certificate, `boot-anything.cer`, is public: PCs need it to check signatures.

Boot-Anything signs its own iPXE with that key as `boot-anything.efi`. There are two ways to make a PC trust
it. Both need someone at the PC once.

**Through the shim (MOK)**, which works on every PC that starts the signed iPXE:

1. On a USB stick formatted as FAT, put these files from `data/tftp/signed/`: `snponly-shim.efi`
   as `EFI/BOOT/BOOTX64.EFI`, `mmx64.efi` as `EFI/BOOT/mmx64.efi`, `boot-anything.efi` as
   `EFI/BOOT/ipxe.efi`, and `boot-anything.cer` at the top.
2. Start the PC from the stick with Secure Boot on. A blue box says *ERROR, Verification failed:
   (0x1A) Security Violation*. Press Enter.
3. *Shim UEFI key management* counts down from 10 seconds. Press any key before it ends, or the
   PC moves on to its next boot device and you have to start again.
4. In *Perform MOK management*, choose *Enroll key from disk*.
5. *Select Key* lists the disks; choose the stick, then `boot-anything.cer`.
6. In *[Enroll MOK]*, choose *Continue*, and answer *Yes* to *Enroll the key(s)?*.
7. Back in *Perform MOK management*, choose *Reboot*.
8. Take the stick out. From now on the PC starts the graphical menu from the network, with
   Secure Boot on. (Left in, the stick starts Boot-Anything's iPXE without a network.)

The MOK way was tried end to end in a virtual PC. For db, the key was put into the virtual PC's
list with a tool, not through a settings screen, and Boot-Anything's iPXE then started.

**In the firmware's own list (db)**, if the firmware settings offer it: under Secure Boot, find
*Key management*, *db* and *Append* or *Enroll from file*, and choose `boot-anything.cer`. Do not
replace the existing keys, or Windows stops starting.

A PC that trusts this key starts anything the key signed. Keep the key private, and remove it from a
PC you give away: from Linux on that PC, `sudo mokutil --delete boot-anything.cer` and confirm in the
blue screen at the next start (not tried), or delete it from the firmware's db list.

## Signing tool

`bootanything/secureboot.py` writes Authenticode signatures itself, in Python, and asks the `openssl`
command only to sign a hash with the key. That works with OpenSSL 3 on Linux and with LibreSSL,
which macOS has. Its output is checked by `sbverify` from sbsigntools, and starts under Secure Boot
in a virtual PC with the key in its db.

## Try it in a virtual PC

QEMU with Debian's firmware, which enforces Secure Boot with Microsoft's keys:

```bash
# From Debian's ovmf package: OVMF_CODE_4M.secboot.fd and OVMF_VARS_4M.ms.fd
qemu-system-x86_64 -machine q35,smm=on -global driver=cfi.pflash01,property=secure,value=on \
  -drive if=pflash,format=raw,unit=0,file=OVMF_CODE_4M.secboot.fd,readonly=on \
  -drive if=pflash,format=raw,unit=1,file=OVMF_VARS_4M.ms.fd \
  -m 4096 -netdev user,id=n,tftp=data/tftp,bootfile=signed/snponly-shim.efi \
  -device virtio-net-pci,netdev=n,romfile=
```
