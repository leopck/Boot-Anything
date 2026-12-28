/* The Game Boy games that came with the app, and what is known about each. */

#ifndef GAMEBOY_GAMES_H
#define GAMEBOY_GAMES_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TITLE_CAPACITY 48

struct game {
	const char *file;
	char title[TITLE_CAPACITY];
	/* The cartridge's battery memory, where games keep their saves. It lasts as long as the
	 * app runs, because files cannot be written. */
	uint8_t *saved;
	size_t saved_size;
};

struct games {
	struct game *list;
	size_t count;
};

/* Every file named .gb or .gbc, in name order. */
struct games find_games(void);

#endif /* GAMEBOY_GAMES_H */
