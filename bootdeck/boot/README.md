# Boot files

| File | What it is | Source |
|---|---|---|
| `snponly.efi` | iPXE for UEFI computers, with BootDeck's graphical menu | iPXE commit `8a310fe` with the changes in [`ipxe/`](../../ipxe), built by [`ipxe/build.sh`](../../ipxe/build.sh) |
| `undionly.kpxe` | iPXE for older BIOS computers, unchanged | <https://boot.ipxe.org/undionly.kpxe>, iPXE commit `8a310fe` |
| `menu.png` | The menu's background | Drawn by [`ipxe/assets.py`](../../ipxe/assets.py) |

iPXE is free software under the [GNU GPL version 2 or later](../../LICENSE). Its source is at
<https://github.com/ipxe/ipxe>.
