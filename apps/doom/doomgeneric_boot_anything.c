/* Doom on the Boot-Anything platform: doomgeneric's DG_ functions, and the game files to use. */

#include <stdio.h>

#include "doomgeneric.h"
#include "platform.h"

/* Doom's key codes, from doomkeys.h, which cannot be included here because platform.h uses the
 * same names. */
enum {
	DOOM_RIGHT = 0xae,
	DOOM_LEFT = 0xac,
	DOOM_UP = 0xad,
	DOOM_DOWN = 0xaf,
	DOOM_USE = 0xa2,
	DOOM_FIRE = 0xa3,
	DOOM_BACKSPACE = 0x7f,
	DOOM_F1 = 0x80 + 0x3b,
	DOOM_F11 = 0x80 + 0x57,
	DOOM_F12 = 0x80 + 0x58,
	DOOM_SHIFT = 0x80 + 0x36,
	DOOM_ALT = 0x80 + 0x38,
};

/* Doom draws 200 lines for a 4:3 screen, so its pixels are taller than wide. The picture is 240
 * lines, with every fifth line of Doom's shown twice, which gives square pixels. */
#define PICTURE_WIDTH DOOMGENERIC_RESX
#define PICTURE_HEIGHT 240
#define KEY_QUEUE_LENGTH 32

/* The first game file found is played. People who own Doom can add theirs; Freedoom comes with
 * Boot-Anything. */
static const char *const GAMES[] = { "doom.wad", "doom1.wad", "freedoom1.wad" };

static struct platform_screen screen;
static bool is_screen_open;

static const char *find_game(void)
{
	for (size_t i = 0; i < sizeof(GAMES) / sizeof(GAMES[0]); i++) {
		size_t size;
		if (platform_file(GAMES[i], &size))
			return GAMES[i];
	}
	return NULL;
}

/* The screen opens with the first picture, so that Doom's start-up text stays readable. */
void DG_Init(void)
{
}

void DG_DrawFrame(void)
{
	if (!is_screen_open) {
		if (!platform_open_screen(&screen, PICTURE_WIDTH, PICTURE_HEIGHT))
			platform_fail("Doom needs a graphical screen, and this computer's firmware offers none.");
		is_screen_open = true;
	}
	for (unsigned int y = 0; y < PICTURE_HEIGHT; y++) {
		const uint32_t *line = DG_ScreenBuffer + y * DOOMGENERIC_RESY / PICTURE_HEIGHT * DOOMGENERIC_RESX;
		uint32_t *out = screen.pixels + y * PICTURE_WIDTH;
		for (unsigned int x = 0; x < PICTURE_WIDTH; x++)
			out[x] = line[x] & 0xffffff;
	}
	platform_present();
}

void DG_SleepMs(uint32_t ms)
{
	platform_sleep(ms);
}

uint32_t DG_GetTicksMs(void)
{
	return (uint32_t)platform_milliseconds();
}

/* Doom's own key codes. Ctrl fires, Space opens doors, Shift runs and Alt strafes, as in the
 * original game. */
static unsigned char doom_key(enum platform_key key)
{
	switch ((int)key) {
	case KEY_UP:
		return DOOM_UP;
	case KEY_DOWN:
		return DOOM_DOWN;
	case KEY_LEFT:
		return DOOM_LEFT;
	case KEY_RIGHT:
		return DOOM_RIGHT;
	case KEY_CTRL:
		return DOOM_FIRE;
	case ' ':
		return DOOM_USE;
	case KEY_SHIFT:
		return DOOM_SHIFT;
	case KEY_ALT:
		return DOOM_ALT;
	case KEY_BACKSPACE:
		return DOOM_BACKSPACE;
	case KEY_ESCAPE:
	case KEY_ENTER:
	case KEY_TAB:
		return (unsigned char)key;
	default:
		break;
	}
	if (key >= KEY_F1 && key <= KEY_F1 + 9)
		return (unsigned char)(DOOM_F1 + (key - KEY_F1));
	if (key == KEY_F1 + 10)
		return DOOM_F11;
	if (key == KEY_F1 + 11)
		return DOOM_F12;
	if (key > ' ' && key < 127)
		return (unsigned char)key;
	return 0;
}

int DG_GetKey(int *pressed, unsigned char *key)
{
	struct platform_event event;
	while (platform_next_event(&event)) {
		unsigned char translated = doom_key(event.key);
		if (translated) {
			*pressed = event.pressed;
			*key = translated;
			return 1;
		}
	}
	return 0;
}

void DG_SetWindowTitle(const char *title)
{
}

void app_main(void)
{
	printf("Loading the game files...\n");
	const char *game = find_game();
	if (!game)
		platform_fail("Doom needs its game file, freedoom1.wad, doom1.wad or doom.wad, next to doom.efi. "
			      "Boot-Anything's server downloads Freedoom by itself; on a USB stick, copy it there.");
	char *arguments[] = { "doom", "-iwad", (char *)game, NULL };
	doomgeneric_Create(3, arguments);
	for (;;)
		doomgeneric_Tick();
}
