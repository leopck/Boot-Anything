# Boot files

| File | What it is | Source |
|---|---|---|
| `snponly.efi` | iPXE for UEFI computers that start from the network, with Boot-Anything's graphical menu | iPXE commit `8a310fe` with the changes in [`ipxe/`](../../ipxe), built by [`ipxe/build.sh`](../../ipxe/build.sh) |
| `ipxe.efi` | The same iPXE with drivers for most network adapters, for starting from a USB stick or the computer's own disk | The same source and script as `snponly.efi` |
| `undionly.kpxe` | iPXE for older BIOS computers, unchanged | <https://boot.ipxe.org/undionly.kpxe>, iPXE commit `8a310fe` |
| `menu.png` | The background behind text on the graphical screen | Drawn by [`ipxe/assets.py`](../../ipxe/assets.py) |
| `apps/*.efi` | Games that need no operating system | [`apps/`](../../apps), built by [`apps/build.sh`](../../apps/build.sh). `doom.efi` contains doomgeneric (GPL-2.0), `gameboy.efi` contains Peanut-GB (MIT) |
| `pictures/*.png` | Pictures of the games for the menu | Taken from the games. Doom's shows Freedoom (BSD-3-Clause), the Game Boy's shows Tobu Tobu Girl by Tangram Games ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) |

SHA-256 checksums:

```
262cafc3810934298eb454b9ed7eb3918234031cb3f23f41cfb42a4f645d9d80  snponly.efi
ecc13c21fb56fd55a567a9229665332020cc75dee790bdd057c77275dc3d6076  ipxe.efi
f42427db38e06309fa2deff159594641d8d773403de580ef19a7a6e17a656f00  undionly.kpxe
748e12eef50928a1a415abc3574f3173d0b7525e0b9196d98c469b165184d434  menu.png
```

iPXE is free software under the [GNU GPL version 2 or later](../../LICENSE). Its source is at
<https://github.com/ipxe/ipxe>. The menu's fonts, Figtree and JetBrains Mono, are under the SIL Open
Font License; see [`ipxe/fonts/`](../../ipxe/fonts).
