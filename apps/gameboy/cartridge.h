/* What the header of a Game Boy game file says about it. */

#ifndef GAMEBOY_CARTRIDGE_H
#define GAMEBOY_CARTRIDGE_H

#include <stddef.h>
#include <stdint.h>

enum cartridge_kind {
	CARTRIDGE_GAME_BOY,
	/* Made for the Game Boy Color only; the emulator runs original Game Boy games. */
	CARTRIDGE_COLOUR_ONLY,
	/* Too short, or its header checksum is wrong: not a Game Boy game, or a damaged copy. */
	CARTRIDGE_DAMAGED,
};

enum cartridge_kind cartridge_kind(const uint8_t *rom, size_t size);

#endif /* GAMEBOY_CARTRIDGE_H */
