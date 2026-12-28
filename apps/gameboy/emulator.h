/* Running one game with the Peanut-GB emulator. */

#ifndef GAMEBOY_EMULATOR_H
#define GAMEBOY_EMULATOR_H

#include "games.h"
#include "platform.h"

/* The Game Boy's screen, drawn twice as large in each direction. */
#define LCD_SCALE 2
#define PICTURE_WIDTH (160 * LCD_SCALE)
#define PICTURE_HEIGHT (144 * LCD_SCALE)

#define PROBLEM_CAPACITY 160

/* Plays until the person presses Esc, and keeps the game's saves in `game`. Returns false, with
 * the reason in `problem`, if the game cannot run or stops. */
bool play(struct game *game, struct platform_screen *screen, char problem[PROBLEM_CAPACITY]);

#endif /* GAMEBOY_EMULATOR_H */
