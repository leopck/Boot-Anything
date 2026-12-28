/* The numbers drawn over the race. */

#include "render.h"

#include "text.h"

#define MARGIN 14
#define PANEL_ALPHA 200
#define KMH_DIVISOR 50 /* world units per second for 1 km/h on the speedometer */
#define LAP_BANNER_TICKS (TICKS_PER_SECOND * 5 / 2)
#define GO_TICKS TICKS_PER_SECOND

static void panel(const struct canvas *canvas, int x, int y, int width, int height)
{
	fill_rounded(canvas, x, y, width, height, 10, COLOUR_PANEL, PANEL_ALPHA);
	outline_rounded(canvas, x, y, width, height, 10, COLOUR_LINE, OPAQUE);
}

static void draw_position(const struct canvas *canvas, const struct race *race)
{
	struct text text;
	int x = MARGIN + 14;

	panel(canvas, MARGIN, MARGIN, 128, 66);
	draw_text(canvas, &font_small, x, MARGIN + 20, COLOUR_MUTED, "POSITION");
	text_clear(&text);
	text_add_ordinal(&text, race_position(race, PLAYER));
	draw_text(canvas, &font_big, x, MARGIN + 56, COLOUR_TEXT, text.chars);
	x += text_width(&font_big, text.chars) + 6;
	draw_text(canvas, &font_body, x, MARGIN + 56, COLOUR_MUTED, "of 4");
}

static void draw_times(const struct canvas *canvas, const struct race *race)
{
	const struct car *car = &race->cars[PLAYER];
	int width = 196;
	int x = canvas->width - MARGIN - width;
	int lap = car->laps_done + 1 > race->laps ? race->laps : car->laps_done + 1;
	int64_t now = car->finished_at >= 0 ? car->finished_at : race_clock(race);
	struct text text;

	panel(canvas, x, MARGIN, width, 66);
	text_clear(&text);
	text_add(&text, "LAP ");
	text_add_int(&text, lap);
	text_add(&text, " OF ");
	text_add_int(&text, race->laps);
	draw_text(canvas, &font_small, x + 14, MARGIN + 20, COLOUR_MUTED, text.chars);
	if (car->best_lap) {
		text_clear(&text);
		text_add(&text, "BEST ");
		text_add_time(&text, ticks_to_ms(car->best_lap));
		draw_text_right(canvas, &font_small, x + width - 14, MARGIN + 20, COLOUR_ACCENT, text.chars);
	}
	text_clear(&text);
	text_add_time(&text, ticks_to_ms(now));
	draw_text_right(canvas, &font_mono_big, x + width - 14, MARGIN + 56, COLOUR_TEXT, text.chars);
}

static void draw_speed(const struct canvas *canvas, const struct race *race)
{
	const struct car *car = &race->cars[PLAYER];
	int y = canvas->height - MARGIN - 62;
	int x = MARGIN;
	int bar = 140 * car->speed / 14600;
	struct text text;

	panel(canvas, x, y, 168, 62);
	text_clear(&text);
	text_add_int(&text, car->speed / KMH_DIVISOR);
	draw_text_right(canvas, &font_mono_big, x + 86, y + 38, COLOUR_TEXT, text.chars);
	draw_text(canvas, &font_small, x + 92, y + 38, COLOUR_MUTED, "km/h");
	fill_rounded(canvas, x + 14, y + 46, 140, 6, 3, COLOUR_LINE, OPAQUE);
	if (bar > 0)
		fill_rounded(canvas, x + 14, y + 46, bar, 6, 3,
			     car->boost_ticks ? 0xffd27a : COLOUR_ACCENT, OPAQUE);
}

static void draw_boosts(const struct canvas *canvas, const struct race *race)
{
	const struct car *car = &race->cars[PLAYER];
	int width = 150;
	int x = canvas->width - MARGIN - width;
	int y = canvas->height - MARGIN - 62;

	panel(canvas, x, y, width, 62);
	draw_text(canvas, &font_small, x + 14, y + 22, COLOUR_MUTED, "BOOST");
	draw_text_right(canvas, &font_small, x + width - 14, y + 22, COLOUR_MUTED,
			car->boost_ticks ? "GO GO GO" : "Up arrow");
	for (int i = 0; i < BOOST_CHARGES; i++) {
		int pill_x = x + 14 + i * 42;

		if (i < car->boost_charges)
			fill_rounded(canvas, pill_x, y + 34, 36, 14, 7, COLOUR_ACCENT, OPAQUE);
		else
			outline_rounded(canvas, pill_x, y + 34, 36, 14, 7, COLOUR_MUTED, OPAQUE);
	}
}

static void draw_countdown(const struct canvas *canvas, const struct race *race)
{
	static const char *const counts[] = { "3", "2", "1" };
	int centre = canvas->width / 2;

	if (!race_has_started(race)) {
		int64_t second = race->ticks / TICKS_PER_SECOND;

		draw_title(canvas, &font_huge, centre, 200, COLOUR_TEXT, COLOUR_ACCENT, 0,
			   counts[second < 3 ? second : 2]);
	} else if (race_clock(race) < GO_TICKS) {
		draw_title(canvas, &font_huge, centre, 200, 0xfff1a8, COLOUR_ACCENT, 6, "GO!");
	}
}

static void draw_lap_banner(const struct canvas *canvas, const struct race *race)
{
	const struct car *car = &race->cars[PLAYER];
	struct text text;
	int y = 100;

	if (!car->laps_done || car->finished_at >= 0 || race_clock(race) - car->lap_started > LAP_BANNER_TICKS)
		return;
	text_clear(&text);
	text_add(&text, car->laps_done + 1 == race->laps ? "FINAL LAP" : "LAP ");
	if (car->laps_done + 1 != race->laps)
		text_add_int(&text, car->laps_done + 1);
	draw_title(canvas, &font_big, canvas->width / 2, y, COLOUR_TEXT, COLOUR_ACCENT, 5, text.chars);
	text_clear(&text);
	text_add(&text, "Last lap ");
	text_add_time(&text, ticks_to_ms(car->last_lap));
	if (car->last_lap == car->best_lap && car->laps_done > 1)
		text_add(&text, "  -  your best");
	draw_text_centred(canvas, &font_body, canvas->width / 2, y + 26, COLOUR_TEXT, text.chars);
}

static void draw_finish(const struct canvas *canvas, const struct race *race)
{
	struct text text;

	if (race->cars[PLAYER].finished_at < 0)
		return;
	tint_rect(canvas, 0, 150, canvas->width, 90, 0x000000, 120);
	draw_title(canvas, &font_title, canvas->width / 2, 210, 0xfff1a8, COLOUR_ACCENT, 5, "FINISH");
	text_clear(&text);
	text_add(&text, "You came ");
	text_add_ordinal(&text, race_position(race, PLAYER));
	draw_text_centred(canvas, &font_heading, canvas->width / 2, 234, COLOUR_TEXT, text.chars);
}

void draw_hud(const struct canvas *canvas, const struct race *race)
{
	draw_position(canvas, race);
	draw_times(canvas, race);
	draw_speed(canvas, race);
	draw_boosts(canvas, race);
	draw_countdown(canvas, race);
	draw_lap_banner(canvas, race);
	draw_finish(canvas, race);
}
