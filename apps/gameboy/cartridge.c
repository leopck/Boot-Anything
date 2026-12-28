#include "cartridge.h"

enum {
	HEADER_TITLE = 0x134,
	HEADER_COLOUR = 0x143,
	HEADER_CHECKSUM = 0x14d,
	HEADER_END = 0x150,
	COLOUR_ONLY = 0xc0,
};

enum cartridge_kind cartridge_kind(const uint8_t *rom, size_t size)
{
	if (size < HEADER_END)
		return CARTRIDGE_DAMAGED;
	/* The checksum that the Game Boy itself checks before it starts a game. */
	uint8_t checksum = 0;
	for (unsigned int i = HEADER_TITLE; i < HEADER_CHECKSUM; i++)
		checksum = (uint8_t)(checksum - rom[i] - 1);
	if (checksum != rom[HEADER_CHECKSUM])
		return CARTRIDGE_DAMAGED;
	return rom[HEADER_COLOUR] == COLOUR_ONLY ? CARTRIDGE_COLOUR_ONLY : CARTRIDGE_GAME_BOY;
}
