# Games in the boot menu

Some entries in the menu start a game instead of a system: a race, a small cyber cafe to run, Doom,
and a Game Boy with a few free games. Choose them under **Settings**, then **Systems**. They load in seconds, need no disk, and leave the computer as it was. When you quit, the
menu comes back.

## Sundown Rally and LAN Lounge

Both were made for Boot-Anything and are part of it. In **Sundown Rally** you race three opponents along
roads through the desert, the coast and the night. In **LAN Lounge** you run a cyber cafe: buy PCs,
set the price, keep the guests happy. Each shows its keys on the screen.

| Sundown Rally | LAN Lounge |
|---|---|
| ![A race through a desert at sundown](images/racing.gif) | ![A cyber cafe growing from a back room to a grand hall](images/tycoon.gif) |

## Doom

<img src="images/doom.gif" width="480" alt="Doom with the levels of Freedoom">

Boot-Anything plays [Freedoom: Phase 1](https://freedoom.github.io), a free game made for the Doom
engine. If you own Doom, put your `doom.wad` or `doom1.wad` into the folder
`data/games/doom` on the server, and the computer plays that instead.

| Key | Does |
|---|---|
| Arrows | Walk and turn |
| Ctrl | Fire |
| Space | Open doors, press switches |
| Shift, held | Run |
| Alt, held | Step sideways |
| 1 to 7 | Choose a weapon |
| Esc | Menu, and Quit Game to return to the boot menu |

- Hold Ctrl or Shift first, then the arrows. Most keyboards repeat only the key pressed last, so
  pressing a second arrow stops the first.
- Games cannot be saved, because the computer has nowhere to keep them. There is no sound.

## Game Boy

<img src="images/gameboy.gif" width="480" alt="Tobu Tobu Girl on the Game Boy">

The list shows every game on the server; choose one with the arrows and Enter.

| Key | Game Boy button |
|---|---|
| Arrows | Direction pad |
| X or Ctrl | A |
| Z or Alt | B |
| Enter | Start |
| Shift or Backspace | Select |
| Esc | Back to the list, and from the list back to the boot menu |

- Add games you own as `.gb` files to `data/games/gameboy` on the server. Underscores in the file name show as spaces.
- It plays games for the original Game Boy. Games made only for the Game Boy Color say so and do
  not start; games that work on both play in black and white.
- Saved games last until you leave the Game Boy. Then they are gone, because the server cannot
  receive them.

These games come with Boot-Anything, each from its own project:

| Game | By | Licence |
|---|---|---|
| [Libbet and the Magic Floor](https://github.com/pinobatch/libbet) | Damian Yerrick | zlib |
| [Shock Lobster](https://github.com/tbsp/shock-lobster) | Dave VanEe | zlib |
| [Tobu Tobu Girl](https://github.com/SimonLarsen/tobutobugirl) | Tangram Games | MIT; graphics and sound [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

## From a USB stick

The games work without Boot-Anything too. On a FAT-formatted stick, copy one of the files from
`bootanything/boot/apps`, such as `doom.efi`, to
`EFI/BOOT/BOOTX64.EFI`, and the game files next to it: `freedoom1.wad` for Doom, `.gb` files for
the Game Boy. Choose the stick in the computer's boot menu, with Secure Boot turned off.

## Good to know

- Game files are readable by everybody on your network, like every file for booting computers.
- If the picture stays black, the computer's firmware offers no graphics mode; the game then
  says so and returns to the menu.
