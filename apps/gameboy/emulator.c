#include "emulator.h"

#include <setjmp.h>
#include <stdio.h>
#include <string.h>

#include "cartridge.h"

#define ENABLE_SOUND 0
#include "peanut_gb.h"

/* The Game Boy shows 4194304 / 70224 = 59.73 pictures a second. */
#define FRAME_US 16743
/* After a longer delay, such as a slow computer, the game continues from now instead of racing to
 * catch up. */
#define MAX_LATE_US 100000

/* Light to dark, in the soft green of the first Game Boy. */
static const uint32_t SHADES[4] = { 0xd6e1b3, 0x9aa877, 0x55603f, 0x1c2416 };

struct session {
	struct gb_s gb;
	const uint8_t *rom;
	size_t rom_size;
	struct game *game;
	struct platform_screen *screen;
	bool held[KEY_COUNT];
	jmp_buf on_error;
	char *problem;
};

static struct session *session_of(struct gb_s *gb)
{
	return gb->direct.priv;
}

static uint8_t read_rom(struct gb_s *gb, const uint_fast32_t address)
{
	struct session *session = session_of(gb);
	return address < session->rom_size ? session->rom[address] : 0xff;
}

static uint8_t read_saved(struct gb_s *gb, const uint_fast32_t address)
{
	struct game *game = session_of(gb)->game;
	return address < game->saved_size ? game->saved[address] : 0xff;
}

static void write_saved(struct gb_s *gb, const uint_fast32_t address, const uint8_t value)
{
	struct game *game = session_of(gb)->game;
	if (address < game->saved_size)
		game->saved[address] = value;
}

/* Peanut-GB must not continue after an error, so this leaves the game. */
static void stop_on_error(struct gb_s *gb, const enum gb_error_e error, const uint16_t address)
{
	struct session *session = session_of(gb);
	const char *what = error == GB_INVALID_OPCODE ? "an instruction that does not exist"
			   : error == GB_INVALID_READ ? "a read from memory that does not exist"
			   : error == GB_INVALID_WRITE ? "a write to memory that does not exist"
			   : "something the emulator cannot do";
	snprintf(session->problem, PROBLEM_CAPACITY, "The game stopped: it tried %s, at %04X.", what, address);
	longjmp(session->on_error, 1);
}

static void draw_line(struct gb_s *gb, const uint8_t *pixels, const uint_fast8_t line)
{
	struct platform_screen *screen = session_of(gb)->screen;
	uint32_t *row = screen->pixels + (size_t)line * LCD_SCALE * PICTURE_WIDTH;
	for (unsigned int x = 0; x < LCD_WIDTH; x++) {
		uint32_t colour = SHADES[pixels[x] & 3];
		for (unsigned int i = 0; i < LCD_SCALE; i++)
			row[x * LCD_SCALE + i] = colour;
	}
	for (unsigned int i = 1; i < LCD_SCALE; i++)
		memcpy(row + i * PICTURE_WIDTH, row, PICTURE_WIDTH * sizeof(*row));
}

/* Keys for each button. Ctrl, Alt and Shift work best for buttons that are held, because the
 * firmware reports when they are let go; other keys count as held while they repeat. */
static const struct {
	uint8_t button;
	enum platform_key keys[2];
} BUTTONS[] = {
	{ JOYPAD_UP, { KEY_UP, KEY_UP } },
	{ JOYPAD_DOWN, { KEY_DOWN, KEY_DOWN } },
	{ JOYPAD_LEFT, { KEY_LEFT, KEY_LEFT } },
	{ JOYPAD_RIGHT, { KEY_RIGHT, KEY_RIGHT } },
	{ JOYPAD_A, { 'x', KEY_CTRL } },
	{ JOYPAD_B, { 'z', KEY_ALT } },
	{ JOYPAD_START, { KEY_ENTER, KEY_ENTER } },
	{ JOYPAD_SELECT, { KEY_SHIFT, KEY_BACKSPACE } },
};

/* Returns false when the person asks to leave the game. */
static bool read_buttons(struct session *session)
{
	struct platform_event event;
	while (platform_next_event(&event)) {
		if (event.key == KEY_ESCAPE && event.pressed)
			return false;
		session->held[event.key] = event.pressed;
	}
	uint8_t joypad = 0xff; /* A button that is down reads as 0. */
	for (size_t i = 0; i < sizeof(BUTTONS) / sizeof(BUTTONS[0]); i++) {
		if (session->held[BUTTONS[i].keys[0]] || session->held[BUTTONS[i].keys[1]])
			joypad &= (uint8_t)~BUTTONS[i].button;
	}
	session->gb.direct.joypad = joypad;
	return true;
}

static void wait_for_frame(uint64_t *deadline_us)
{
	*deadline_us += FRAME_US;
	uint64_t now_us = platform_milliseconds() * 1000;
	if (now_us > *deadline_us + MAX_LATE_US)
		*deadline_us = now_us;
	while (platform_milliseconds() * 1000 < *deadline_us)
		platform_sleep(1);
}

static bool prepare_saves(struct session *session)
{
	size_t size;
	if (gb_get_save_size_s(&session->gb, &size) != 0)
		return false;
	struct game *game = session->game;
	if (!game->saved && size > 0) {
		game->saved = platform_allocate(size);
		game->saved_size = size;
	}
	return true;
}

static bool start(struct session *session)
{
	switch (cartridge_kind(session->rom, session->rom_size)) {
	case CARTRIDGE_COLOUR_ONLY:
		snprintf(session->problem, PROBLEM_CAPACITY, "%s needs a Game Boy Color, which this emulator is not.",
			 session->game->title);
		return false;
	case CARTRIDGE_DAMAGED:
		snprintf(session->problem, PROBLEM_CAPACITY, "%s is not a Game Boy game, or the file is damaged.",
			 session->game->title);
		return false;
	case CARTRIDGE_GAME_BOY:
		break;
	}
	if (gb_init(&session->gb, read_rom, read_saved, write_saved, stop_on_error, session) != GB_INIT_NO_ERROR ||
	    !prepare_saves(session)) {
		snprintf(session->problem, PROBLEM_CAPACITY, "%s uses a cartridge type that the emulator does not know.",
			 session->game->title);
		return false;
	}
	gb_init_lcd(&session->gb, draw_line);
	return true;
}

static bool run(struct session *session)
{
	if (setjmp(session->on_error))
		return false;
	if (!start(session))
		return false;
	uint64_t deadline_us = platform_milliseconds() * 1000;
	while (read_buttons(session)) {
		gb_run_frame(&session->gb);
		platform_present();
		wait_for_frame(&deadline_us);
	}
	return true;
}

bool play(struct game *game, struct platform_screen *screen, char problem[PROBLEM_CAPACITY])
{
	size_t size;
	const uint8_t *rom = platform_file(game->file, &size);
	if (!rom) {
		snprintf(problem, PROBLEM_CAPACITY, "%s could not be read.", game->title);
		return false;
	}
	struct session *session = platform_allocate(sizeof(*session));
	/* Set field by field: the emulator's state is too large to build on the stack. */
	session->rom = rom;
	session->rom_size = size;
	session->game = game;
	session->screen = screen;
	session->problem = problem;
	bool is_fine = run(session);
	platform_free(session);
	return is_fine;
}
