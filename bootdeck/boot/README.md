# Boot files

| File | What it is | Source |
|---|---|---|
| `snponly.efi` | iPXE for UEFI computers that start from the network, with BootDeck's graphical menu | iPXE commit `8a310fe` with the changes in [`ipxe/`](../../ipxe), built by [`ipxe/build.sh`](../../ipxe/build.sh) |
| `ipxe.efi` | The same iPXE with drivers for most network adapters, for starting from a USB stick or the computer's own disk | The same source and script as `snponly.efi` |
| `undionly.kpxe` | iPXE for older BIOS computers, unchanged | <https://boot.ipxe.org/undionly.kpxe>, iPXE commit `8a310fe` |
| `menu.png` | The background behind text on the graphical screen | Drawn by [`ipxe/assets.py`](../../ipxe/assets.py) |
| `apps/*.efi` | Games that need no operating system | [`apps/`](../../apps), built by [`apps/build.sh`](../../apps/build.sh). `doom.efi` contains doomgeneric (GPL-2.0), `gameboy.efi` contains Peanut-GB (MIT) |
| `pictures/*.png` | Pictures of the games for the menu | Taken from the games. Doom's shows Freedoom (BSD-3-Clause), the Game Boy's shows Tobu Tobu Girl by Tangram Games ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) |

SHA-256 checksums:

```
e050fa0c2600c910b3e4015aa339b697937cff43afd3dfe21c701de45cdcb655  snponly.efi
46dcb3a0718eb001f783d9842923d2e698d97afa25d622752bdaa548f22b57eb  ipxe.efi
f42427db38e06309fa2deff159594641d8d773403de580ef19a7a6e17a656f00  undionly.kpxe
748e12eef50928a1a415abc3574f3173d0b7525e0b9196d98c469b165184d434  menu.png
```

iPXE is free software under the [GNU GPL version 2 or later](../../LICENSE). Its source is at
<https://github.com/ipxe/ipxe>. The menu's fonts, Figtree and JetBrains Mono, are under the SIL Open
Font License; see [`ipxe/fonts/`](../../ipxe/fonts).
