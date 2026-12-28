/* Sundown Rally: a road race against three computer drivers on three tracks.
 *
 * Screens: the title (with a race driving itself behind it), choosing a track, the race, the
 * pause menu and the results. Escape on the title returns to the boot menu.
 */

#include "input.h"
#include "platform.h"
#include "render.h"
#include "text.h"
#include "trace.h"

#define FRAME_MS 16
#define LONGEST_FRAME_MS 250
#define NUDGE_MS 200          /* a fresh key press steers fully for this long */
#define RESULTS_DELAY_TICKS (TICKS_PER_SECOND * 4)
#define END_OF_RACE_TICKS ((int64_t)TICKS_PER_SECOND * 600)
#define PREVIEW_WIDTH 172
#define PREVIEW_HEIGHT 100
#define CARD_WIDTH 192
#define CARD_GAP 12
#define LAP_CHOICES 3
/* The speedometer shows MAX_SPEED as 240 km/h, which makes a world unit 1/180 metre. */
#define UNITS_PER_TENTH_KM 18000

static const int lap_choices[LAP_CHOICES] = { 1, 3, 5 };
static const char *const racer_names[RACERS] = { "You", "Teal", "Violet", "Gold" };
static const uint32_t racer_colours[RACERS] = { 0xff8a4c, 0x2fc4b2, 0x9a78f0, 0xf2c94c };

enum screen { SCREEN_TITLE, SCREEN_SELECT, SCREEN_RACE, SCREEN_PAUSE, SCREEN_RESULTS, SCREEN_QUIT };
enum pause_choice { PAUSE_RESUME, PAUSE_RESTART, PAUSE_QUIT, PAUSE_CHOICES };
enum results_choice { RESULTS_AGAIN, RESULTS_CHANGE, RESULTS_CHOICES };

struct game {
	struct canvas canvas;
	struct art art;
	struct track tracks[TRACK_COUNT];
	struct sprite previews[TRACK_COUNT];
	struct input input;
	struct race race;
	struct view view;
	enum screen screen;
	int track;
	int laps_choice;
	int menu_choice;
	int demo_track;
	int64_t record_ticks[TRACK_COUNT]; /* best lap per track since the game started, 0 for none */
	bool new_record;
	uint64_t now;
	uint64_t steps_owed; /* in 1/1000 ticks */
};

static void start_race(struct game *game, int track, bool demo)
{
	race_start(&game->race, &game->tracks[track], demo ? 2 : lap_choices[game->laps_choice], demo);
	view_reset(&game->view, &game->race);
	game->steps_owed = 0;
}

static void start_demo(struct game *game)
{
	game->demo_track = (game->demo_track + 1) % TRACK_COUNT;
	start_race(game, game->demo_track, true);
	/* Skip the countdown, so the title opens on cars at speed. */
	for (int i = 0; i < COUNTDOWN_TICKS + TICKS_PER_SECOND * 6; i++) {
		struct race_controls none = { 0, false, false };

		race_step(&game->race, &none);
	}
	view_reset(&game->view, &game->race);
}

static void go_to(struct game *game, enum screen screen)
{
	game->screen = screen;
	game->menu_choice = 0;
	TRACE("screen", screen);
}

/* -- Steering from keys that firmware only repeats ------------------------------------------- */

static bool held(const struct input *input, enum platform_key key, enum platform_key other)
{
	return input->held[key] || input->held[other];
}

/* How hard one direction steers: fully for a moment after the press and once the key repeats
 * (so it is surely held), gently in between, which is when a tap and a hold look the same. */
static int32_t steer_strength(const struct input *input, enum platform_key key, uint64_t now)
{
	if (!input->held[key])
		return 0;
	if (input->repeated[key] || now - input->down_since[key] < NUDGE_MS)
		return STEER_FULL;
	return STEER_FULL / 2;
}

static int32_t steering(const struct input *input, uint64_t now)
{
	int32_t left = steer_strength(input, KEY_LEFT, now);
	int32_t right = steer_strength(input, KEY_RIGHT, now);

	if (!left) left = steer_strength(input, 'a', now);
	if (!right) right = steer_strength(input, 'd', now);
	if (left && right) {
		/* The key pressed last wins: the other is about to time out. */
		bool left_newer = input->down_since[KEY_LEFT] > input->down_since[KEY_RIGHT];

		return left_newer ? -left : right;
	}
	return right - left;
}

static bool fresh_press(const struct input *input, enum platform_key key)
{
	return input_was_pressed(input, key) && !input->repeated[key];
}

static struct race_controls race_controls(const struct input *input, uint64_t now)
{
	struct race_controls controls;

	controls.steer = steering(input, now);
	controls.brake = held(input, KEY_DOWN, 's');
	controls.boost = fresh_press(input, KEY_UP) || fresh_press(input, 'w') || fresh_press(input, ' ');
	return controls;
}

/* -- Time --------------------------------------------------------------------------------------- */

/* Runs the race for the time that passed, in whole ticks; the first gets the fresh key presses. */
static void run_race(struct game *game, uint64_t elapsed_ms, const struct race_controls *controls)
{
	struct race_controls held_only = *controls;

	held_only.boost = false;
	game->steps_owed += elapsed_ms * TICKS_PER_SECOND;
	for (bool first = true; game->steps_owed >= 1000; first = false) {
		game->steps_owed -= 1000;
		race_step(&game->race, first ? controls : &held_only);
		view_follow(&game->view, &game->race);
	}
}

/* -- Screens ------------------------------------------------------------------------------------ */

static void hint(const struct canvas *canvas, const char *text)
{
	fill_gradient(canvas, 0, canvas->height - 34, canvas->width, 34, 0x000000, 0x0a0d0f);
	tint_rect(canvas, 0, canvas->height - 34, canvas->width, 34, 0x000000, 140);
	draw_text_centred(canvas, &font_small, canvas->width / 2, canvas->height - 13, COLOUR_MUTED, text);
}

static void draw_title_screen(struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	bool blink = (game->now / 600) % 2 == 0;

	draw_world(canvas, &game->art, &game->race, &game->view);
	for (int row = 0; row < 240; row++)
		tint_rect(canvas, 0, row, canvas->width, 1, COLOUR_BACKGROUND,
			  (unsigned int)(row < 160 ? 170 : 170 - (row - 160) * 170 / 80));
	draw_title(canvas, &font_title, canvas->width / 2, 104, 0xffe08a, 0xff5a5a, 5, "SUNDOWN");
	draw_title(canvas, &font_title, canvas->width / 2, 164, 0xffe08a, 0xff5a5a, 5, "RALLY");
	fill_rounded(canvas, canvas->width / 2 - 218, 180, 436, 26, 13, 0x000000, 130);
	draw_text_centred(canvas, &font_body, canvas->width / 2, 198, COLOUR_TEXT,
			  "Three tracks, three rivals, straight from the boot menu.");
	if (blink)
		draw_text_centred(canvas, &font_heading, canvas->width / 2, 300, COLOUR_ACCENT,
				  "Press Enter to race");
	hint(canvas, "Left and Right steer   -   Up boosts   -   Down brakes   -   Esc leaves");
}

static void draw_track_card(struct game *game, int index, int x, int y)
{
	const struct canvas *canvas = &game->canvas;
	const struct track *track = &game->tracks[index];
	bool chosen = index == game->track;
	struct text text;
	int inner = x + 10;

	fill_rounded(canvas, x, y, CARD_WIDTH, 214, 14, chosen ? COLOUR_SELECTED : COLOUR_PANEL, 235);
	outline_rounded(canvas, x, y, CARD_WIDTH, 214, 14, chosen ? COLOUR_ACCENT : COLOUR_LINE, OPAQUE);
	if (chosen)
		outline_rounded(canvas, x + 1, y + 1, CARD_WIDTH - 2, 212, 13, COLOUR_ACCENT, OPAQUE);
	draw_sprite(canvas, &game->previews[index], inner, y + 10, chosen ? OPAQUE : 170);
	draw_text(canvas, &font_heading, inner + 2, y + 136, chosen ? COLOUR_TEXT : COLOUR_MUTED, track->name);
	draw_text(canvas, &font_body, inner + 2, y + 158, COLOUR_MUTED, track->place);
	text_clear(&text);
	text_add_int(&text, track->length / UNITS_PER_TENTH_KM / 10);
	text_add_char(&text, '.');
	text_add_int(&text, track->length / UNITS_PER_TENTH_KM % 10);
	text_add(&text, " km a lap");
	draw_text(canvas, &font_small, inner + 2, y + 182, COLOUR_MUTED, text.chars);
	text_clear(&text);
	if (game->record_ticks[index]) {
		text_add(&text, "Best lap ");
		text_add_time(&text, ticks_to_ms(game->record_ticks[index]));
	} else {
		text_add(&text, "No best lap yet");
	}
	draw_text(canvas, &font_small, inner + 2, y + 200, game->record_ticks[index] ? COLOUR_ACCENT : COLOUR_MUTED,
		  text.chars);
}

static void draw_select_screen(struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	int left = (canvas->width - TRACK_COUNT * CARD_WIDTH - (TRACK_COUNT - 1) * CARD_GAP) / 2;
	struct text text;

	draw_world(canvas, &game->art, &game->race, &game->view);
	tint_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND, 200);
	draw_text_centred(canvas, &font_big, canvas->width / 2, 52, COLOUR_TEXT, "Choose a track");
	for (int i = 0; i < TRACK_COUNT; i++)
		draw_track_card(game, i, left + i * (CARD_WIDTH + CARD_GAP), 74);
	text_clear(&text);
	text_add(&text, "<   ");
	text_add_int(&text, lap_choices[game->laps_choice]);
	text_add(&text, lap_choices[game->laps_choice] == 1 ? " lap   >" : " laps   >");
	fill_rounded(canvas, canvas->width / 2 - 80, 300, 160, 34, 17, COLOUR_PANEL, 235);
	draw_text_centred(canvas, &font_heading, canvas->width / 2, 324, COLOUR_TEXT, text.chars);
	hint(canvas, "Left and Right choose a track   -   Up and Down change laps   -   Enter starts");
}

static void draw_menu(const struct canvas *canvas, const char *title, const char *const *choices,
		      int count, int chosen, int y)
{
	int width = 260;
	int x = (canvas->width - width) / 2;
	int height = 70 + count * 40;

	fill_rounded(canvas, x, y, width, height, 16, COLOUR_PANEL, 240);
	outline_rounded(canvas, x, y, width, height, 16, COLOUR_LINE, OPAQUE);
	draw_text_centred(canvas, &font_heading, canvas->width / 2, y + 38, COLOUR_TEXT, title);
	for (int i = 0; i < count; i++) {
		int row = y + 56 + i * 40;

		if (i == chosen)
			fill_rounded(canvas, x + 16, row, width - 32, 34, 10, COLOUR_SELECTED, OPAQUE);
		draw_text_centred(canvas, &font_body, canvas->width / 2, row + 23,
				  i == chosen ? COLOUR_ACCENT : COLOUR_TEXT, choices[i]);
	}
}

static void draw_pause_screen(struct game *game)
{
	static const char *const choices[PAUSE_CHOICES] = { "Carry on", "Start again", "Leave the race" };

	draw_world(&game->canvas, &game->art, &game->race, &game->view);
	draw_hud(&game->canvas, &game->race);
	tint_rect(&game->canvas, 0, 0, game->canvas.width, game->canvas.height, 0x000000, 130);
	draw_menu(&game->canvas, "Paused", choices, PAUSE_CHOICES, game->menu_choice, 110);
}

static void draw_result_row(const struct canvas *canvas, const struct race *race, int car, int y)
{
	const struct car *racer = &race->cars[car];
	struct text text;
	int x = 120;

	if (car == PLAYER)
		fill_rounded(canvas, x - 12, y - 24, 424, 34, 10, COLOUR_SELECTED, OPAQUE);
	text_clear(&text);
	text_add_ordinal(&text, race_position(race, car));
	draw_text(canvas, &font_heading, x, y, car == PLAYER ? COLOUR_ACCENT : COLOUR_TEXT, text.chars);
	fill_circle(canvas, x + 62, y - 7, 6, racer_colours[car], OPAQUE);
	draw_text(canvas, &font_body, x + 76, y, COLOUR_TEXT, racer_names[car]);
	text_clear(&text);
	if (racer->finished_at >= 0)
		text_add_time(&text, ticks_to_ms(racer->finished_at));
	else
		text_add(&text, "still driving");
	draw_text_right(canvas, &font_mono, x + 290, y, COLOUR_TEXT, text.chars);
	text_clear(&text);
	if (racer->best_lap)
		text_add_time(&text, ticks_to_ms(racer->best_lap));
	draw_text_right(canvas, &font_mono, x + 400, y, COLOUR_MUTED, text.chars);
}

static void draw_results_screen(struct game *game)
{
	static const char *const choices[RESULTS_CHOICES] = { "Race again", "Choose a track" };
	const struct canvas *canvas = &game->canvas;
	int order[RACERS];

	draw_world(canvas, &game->art, &game->race, &game->view);
	tint_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND, 190);
	draw_title(canvas, &font_big, canvas->width / 2, 58, 0xffe08a, COLOUR_ACCENT, 5,
		   race_position(&game->race, PLAYER) == 1 ? "You won!" : "Race over");
	if (game->new_record)
		draw_text_centred(canvas, &font_body, canvas->width / 2, 84, COLOUR_ACCENT,
				  "New best lap on this track");
	draw_text_right(canvas, &font_small, 410, 112, COLOUR_MUTED, "TIME");
	draw_text_right(canvas, &font_small, 520, 112, COLOUR_MUTED, "BEST LAP");
	for (int car = 0; car < RACERS; car++)
		order[race_position(&game->race, car) - 1] = car;
	for (int place = 0; place < RACERS; place++)
		draw_result_row(canvas, &game->race, order[place], 146 + place * 40);
	for (int i = 0; i < RESULTS_CHOICES; i++) {
		int x = canvas->width / 2 - 170 + i * 180;
		bool chosen = i == game->menu_choice;

		fill_rounded(canvas, x, 318, 160, 38, 12, chosen ? COLOUR_ACCENT : COLOUR_PANEL, OPAQUE);
		draw_text_centred(canvas, &font_body, x + 80, 342, chosen ? COLOUR_BACKGROUND : COLOUR_TEXT,
				  choices[i]);
	}
}

/* -- Keys on each screen -------------------------------------------------------------------- */

static bool pressed(const struct input *input, enum platform_key key)
{
	return input_was_pressed(input, key);
}

static void choose(int *choice, int count, const struct input *input, enum platform_key back,
		   enum platform_key forward)
{
	if (pressed(input, back))
		*choice = (*choice + count - 1) % count;
	if (pressed(input, forward))
		*choice = (*choice + 1) % count;
}

static void begin_race(struct game *game)
{
	start_race(game, game->track, false);
	game->new_record = false;
	input_reset(&game->input);
	TRACE("race_track", game->track);
	go_to(game, SCREEN_RACE);
}

static void finish_race(struct game *game)
{
	struct car *player = &game->race.cars[PLAYER];
	int64_t *record = &game->record_ticks[game->track];

	race_run_to_end(&game->race, END_OF_RACE_TICKS);
	if (player->best_lap && (!*record || player->best_lap < *record)) {
		*record = player->best_lap;
		game->new_record = true;
	}
	TRACE("finish_position", race_position(&game->race, PLAYER));
	go_to(game, SCREEN_RESULTS);
}

static void update_title(struct game *game)
{
	if (pressed(&game->input, KEY_ESCAPE))
		go_to(game, SCREEN_QUIT);
	else if (pressed(&game->input, KEY_ENTER) || pressed(&game->input, ' '))
		go_to(game, SCREEN_SELECT);
}

static void update_select(struct game *game)
{
	choose(&game->track, TRACK_COUNT, &game->input, KEY_LEFT, KEY_RIGHT);
	choose(&game->laps_choice, LAP_CHOICES, &game->input, KEY_DOWN, KEY_UP);
	if (pressed(&game->input, KEY_ESCAPE))
		go_to(game, SCREEN_TITLE);
	else if (pressed(&game->input, KEY_ENTER))
		begin_race(game);
}

static void update_race(struct game *game)
{
	const struct car *player = &game->race.cars[PLAYER];

	if (pressed(&game->input, KEY_ESCAPE) && player->finished_at < 0) {
		go_to(game, SCREEN_PAUSE);
		return;
	}
	if (player->finished_at >= 0 && race_clock(&game->race) - player->finished_at > RESULTS_DELAY_TICKS)
		finish_race(game);
}

static void update_pause(struct game *game)
{
	choose(&game->menu_choice, PAUSE_CHOICES, &game->input, KEY_UP, KEY_DOWN);
	if (pressed(&game->input, KEY_ESCAPE)) {
		go_to(game, SCREEN_RACE);
	} else if (pressed(&game->input, KEY_ENTER)) {
		if (game->menu_choice == PAUSE_RESUME) {
			go_to(game, SCREEN_RACE);
		} else if (game->menu_choice == PAUSE_RESTART) {
			begin_race(game);
		} else {
			start_demo(game);
			go_to(game, SCREEN_TITLE);
		}
	}
	input_reset(&game->input);
}

static void update_results(struct game *game)
{
	choose(&game->menu_choice, RESULTS_CHOICES, &game->input, KEY_LEFT, KEY_RIGHT);
	if (pressed(&game->input, KEY_ESCAPE)) {
		start_demo(game);
		go_to(game, SCREEN_SELECT);
	} else if (pressed(&game->input, KEY_ENTER)) {
		if (game->menu_choice == RESULTS_AGAIN) {
			begin_race(game);
		} else {
			start_demo(game);
			go_to(game, SCREEN_SELECT);
		}
	}
}

/* -- Frames ----------------------------------------------------------------------------------- */

static void update(struct game *game, uint64_t elapsed_ms)
{
	struct race_controls controls = race_controls(&game->input, game->now);
	enum screen before = game->screen;

	if (game->screen == SCREEN_TITLE)
		update_title(game);
	else if (game->screen == SCREEN_SELECT)
		update_select(game);
	else if (game->screen == SCREEN_RACE)
		update_race(game);
	else if (game->screen == SCREEN_PAUSE)
		update_pause(game);
	else if (game->screen == SCREEN_RESULTS)
		update_results(game);
	if (game->screen == SCREEN_PAUSE || game->screen != before)
		return;
	run_race(game, elapsed_ms, &controls);
	if (game->screen != SCREEN_RACE && game->race.autopilot && race_all_finished(&game->race) &&
	    game->screen != SCREEN_RESULTS)
		start_demo(game);
}

static void draw(struct game *game)
{
	if (game->screen == SCREEN_TITLE) {
		draw_title_screen(game);
	} else if (game->screen == SCREEN_SELECT) {
		draw_select_screen(game);
	} else if (game->screen == SCREEN_RACE) {
		draw_world(&game->canvas, &game->art, &game->race, &game->view);
		draw_hud(&game->canvas, &game->race);
	} else if (game->screen == SCREEN_PAUSE) {
		draw_pause_screen(game);
	} else if (game->screen == SCREEN_RESULTS) {
		draw_results_screen(game);
	}
}

/* -- Starting up ------------------------------------------------------------------------------ */

/* A small picture of the start of each track for the track cards, averaged down from a frame. */
static void make_previews(struct game *game)
{
	const struct canvas *canvas = &game->canvas;

	for (int i = 0; i < TRACK_COUNT; i++) {
		struct sprite *preview = &game->previews[i];

		start_race(game, i, true);
		for (int tick = 0; tick < COUNTDOWN_TICKS + TICKS_PER_SECOND * 3; tick++) {
			struct race_controls none = { 0, false, false };

			race_step(&game->race, &none);
		}
		draw_world(canvas, &game->art, &game->race, &game->view);
		preview->width = PREVIEW_WIDTH;
		preview->height = PREVIEW_HEIGHT;
		preview->pixels = platform_allocate(PREVIEW_WIDTH * PREVIEW_HEIGHT * 4);
		for (int y = 0; y < PREVIEW_HEIGHT; y++) {
			for (int x = 0; x < PREVIEW_WIDTH; x++) {
				int source_x = x * canvas->width / PREVIEW_WIDTH;
				int source_y = y * canvas->height / PREVIEW_HEIGHT;
				const uint32_t *source = canvas->pixels + source_y * canvas->width + source_x;
				uint32_t sum_red_blue = 0;
				uint32_t sum_green = 0;

				for (int dy = 0; dy < 4; dy++) {
					for (int dx = 0; dx < 3; dx++) {
						sum_red_blue += source[dy * canvas->width + dx] & 0xff00ff;
						sum_green += source[dy * canvas->width + dx] & 0x00ff00;
					}
				}
				preview->pixels[y * PREVIEW_WIDTH + x] =
					0xff000000u | ((sum_red_blue / 12) & 0xff00ff) | ((sum_green / 12) & 0x00ff00);
			}
		}
	}
}

static void show_loading(const struct canvas *canvas)
{
	fill_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND);
	draw_text_centred(canvas, &font_heading, canvas->width / 2, canvas->height / 2, COLOUR_MUTED,
			  "Getting the cars ready...");
	platform_present();
}

static void open_game(struct game *game)
{
	struct platform_screen screen;

	if (!platform_open_screen(&screen, SCREEN_WIDTH, SCREEN_HEIGHT))
		platform_fail("Sundown Rally needs a graphical screen, and this computer has none.");
	game->canvas.pixels = screen.pixels;
	game->canvas.width = (int)screen.width;
	game->canvas.height = (int)screen.height;
	show_loading(&game->canvas);
	tracks_build(game->tracks);
	art_load(&game->art);
	make_previews(game);
	game->laps_choice = 1;
	game->demo_track = TRACK_COUNT - 1;
	start_demo(game);
	go_to(game, SCREEN_TITLE);
}

void app_main(void)
{
	struct game *game = platform_allocate(sizeof(*game));
	uint64_t last;

	open_game(game);
	last = platform_milliseconds();
	while (game->screen != SCREEN_QUIT) {
		uint64_t elapsed;

		game->now = platform_milliseconds();
		elapsed = game->now - last;
		elapsed = elapsed > LONGEST_FRAME_MS ? LONGEST_FRAME_MS : elapsed;
		last = game->now;
		input_update(&game->input, game->now);
		update(game, elapsed);
		draw(game);
		platform_present();
		elapsed = platform_milliseconds() - game->now;
		if (elapsed < FRAME_MS)
			platform_sleep((unsigned int)(FRAME_MS - elapsed));
	}
}
