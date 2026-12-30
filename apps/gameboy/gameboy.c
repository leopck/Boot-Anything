/* A Game Boy that starts from the boot menu: a list of the games that came along, and the
 * emulator for the one chosen. */

#include <stdio.h>

#include "draw.h"
#include "emulator.h"
#include "games.h"

#define MARGIN 16
#define TITLE_BASELINE 30
#define LIST_TOP 44
#define ROW_HEIGHT 22
#define VISIBLE_ROWS 7
#define HELP_TOP 214
#define HELP_LINE_HEIGHT 15
#define POLL_MS 15

static const char HELP[] =
	"Enter starts a game, Esc leaves. In a game: arrows, X is A, Z is B, Enter is Start, Shift is "
	"Select, Esc comes back here.";
static const char SAVES[] = "Saved games last until you leave the Game Boy.";
static const char NO_GAMES[] =
	"There are no games yet. Copy .gb files into Boot-Anything's Game Boy folder, or next to gameboy.efi "
	"on a USB stick.";

struct chooser {
	struct games games;
	size_t selected;
	size_t first_shown;
	/* Esc ended the last game. Its repeats must not leave the list as well. */
	bool is_ignoring_escape;
	char problem[PROBLEM_CAPACITY];
};

static void draw_row(const struct canvas *canvas, const struct chooser *chooser, size_t index, int top)
{
	bool is_selected = index == chooser->selected;
	if (is_selected) {
		fill_rounded(canvas, MARGIN - 8, top, canvas->width - 2 * (MARGIN - 8), ROW_HEIGHT - 2, 6,
			     COLOUR_SELECTED, OPAQUE);
		fill_rounded(canvas, MARGIN - 8, top + 5, 3, ROW_HEIGHT - 12, 1, COLOUR_ACCENT, OPAQUE);
	}
	draw_text(canvas, &font_body, MARGIN, top + 15, is_selected ? COLOUR_TEXT : COLOUR_MUTED,
		  chooser->games.list[index].title);
}

static void draw_list(const struct canvas *canvas, const struct chooser *chooser)
{
	size_t count = chooser->games.count;
	for (size_t row = 0; row < VISIBLE_ROWS && chooser->first_shown + row < count; row++)
		draw_row(canvas, chooser, chooser->first_shown + row, LIST_TOP + (int)row * ROW_HEIGHT);
	if (chooser->first_shown + VISIBLE_ROWS < count)
		draw_text_right(canvas, &font_small, canvas->width - MARGIN, LIST_TOP + VISIBLE_ROWS * ROW_HEIGHT + 2,
				COLOUR_MUTED, "more below");
}

static void draw_chooser(const struct canvas *canvas, const struct chooser *chooser)
{
	fill_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND);
	draw_text(canvas, &font_heading, MARGIN, TITLE_BASELINE, COLOUR_TEXT, "Game Boy");
	if (chooser->games.count == 0) {
		draw_paragraph(canvas, &font_body, MARGIN, LIST_TOP + 20, canvas->width - 2 * MARGIN, 19,
			       COLOUR_TEXT, NO_GAMES);
	} else {
		char count[32];
		snprintf(count, sizeof(count), chooser->games.count == 1 ? "%zu game" : "%zu games",
			 chooser->games.count);
		draw_text_right(canvas, &font_small, canvas->width - MARGIN, TITLE_BASELINE, COLOUR_MUTED, count);
		draw_list(canvas, chooser);
	}
	fill_rect(canvas, MARGIN, HELP_TOP - 6, canvas->width - 2 * MARGIN, 1, COLOUR_LINE);
	int baseline = HELP_TOP + 10;
	if (chooser->problem[0])
		baseline = draw_paragraph(canvas, &font_small, MARGIN, baseline, canvas->width - 2 * MARGIN,
					  HELP_LINE_HEIGHT, COLOUR_ACCENT, chooser->problem);
	baseline = draw_paragraph(canvas, &font_small, MARGIN, baseline, canvas->width - 2 * MARGIN, HELP_LINE_HEIGHT,
				  COLOUR_MUTED, HELP);
	if (!chooser->problem[0])
		draw_paragraph(canvas, &font_small, MARGIN, baseline, canvas->width - 2 * MARGIN, HELP_LINE_HEIGHT,
			       COLOUR_MUTED, SAVES);
}

static void move_selection(struct chooser *chooser, bool is_down)
{
	size_t count = chooser->games.count;
	if (count == 0)
		return;
	chooser->selected = (chooser->selected + (is_down ? 1 : count - 1)) % count;
	if (chooser->selected < chooser->first_shown)
		chooser->first_shown = chooser->selected;
	if (chooser->selected >= chooser->first_shown + VISIBLE_ROWS)
		chooser->first_shown = chooser->selected - VISIBLE_ROWS + 1;
}

enum choice { CHOICE_NONE, CHOICE_PLAY, CHOICE_LEAVE };

static enum choice handle_key(struct chooser *chooser, const struct platform_event *event)
{
	if (event->key == KEY_ESCAPE && !event->pressed)
		chooser->is_ignoring_escape = false;
	if (!event->pressed)
		return CHOICE_NONE;
	switch ((int)event->key) {
	case KEY_UP:
	case KEY_DOWN:
		move_selection(chooser, event->key == KEY_DOWN);
		chooser->problem[0] = 0;
		return CHOICE_NONE;
	case KEY_ENTER:
	case 'x':
		return chooser->games.count ? CHOICE_PLAY : CHOICE_NONE;
	case KEY_ESCAPE:
		return chooser->is_ignoring_escape ? CHOICE_NONE : CHOICE_LEAVE;
	default:
		return CHOICE_NONE;
	}
}

/* Shows the list until the person chooses a game, or leaves. */
static enum choice choose(struct chooser *chooser, const struct platform_screen *screen)
{
	const struct canvas canvas = { screen->pixels, (int)screen->width, (int)screen->height };
	bool is_drawn = false;
	for (;;) {
		if (!is_drawn) {
			draw_chooser(&canvas, chooser);
			platform_present();
			is_drawn = true;
		}
		struct platform_event event;
		while (platform_next_event(&event)) {
			enum choice choice = handle_key(chooser, &event);
			if (choice != CHOICE_NONE)
				return choice;
			is_drawn = false;
		}
		platform_sleep(POLL_MS);
	}
}

void app_main(void)
{
	struct platform_screen screen;
	if (!platform_open_screen(&screen, PICTURE_WIDTH, PICTURE_HEIGHT))
		platform_fail("The Game Boy needs a graphical screen, and this computer's firmware offers none.");
	struct chooser *chooser = platform_allocate(sizeof(*chooser));
	chooser->games = find_games();
	while (choose(chooser, &screen) == CHOICE_PLAY) {
		chooser->problem[0] = 0;
		/* A game ends with Esc, or with a problem to show. */
		chooser->is_ignoring_escape = play(&chooser->games.list[chooser->selected], &screen, chooser->problem);
	}
}
