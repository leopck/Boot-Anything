/* LAN Lounge: run a cyber cafe from the boot menu.
 *
 * Screens: the title (with a busy cafe behind it), the introduction, the game and the end.
 * Escape on the title, or "Back to the boot menu", returns to the boot menu.
 */

#include "game.h"
#include "platform.h"
#include "text.h"
#include "trace.h"

#define FRAME_MS 16
#define LONGEST_FRAME_MS 250
/* Game minutes for each real second at each speed. */
static const uint32_t minutes_per_second[SPEEDS] = { 0, 10, 20, 40 };

/* -- Messages ------------------------------------------------------------------------------- */

static void say(struct game *game, const char *message)
{
	int i = 0;

	for (; message[i] && i < NOTE_LENGTH - 1; i++)
		game->message[i] = message[i];
	game->message[i] = '\0';
	game->message_until = game->now + MESSAGE_MS;
}

/* Says why an action did not happen, or `done` if it did. */
static void report(struct game *game, enum result result, const char *done)
{
	static const char *const reasons[] = {
		[RESULT_DONE] = "",
		[RESULT_NO_MONEY] = "There is not enough money for that.",
		[RESULT_TILE_TAKEN] = "Something already stands there.",
		[RESULT_NOTHING_THERE] = "There is nothing there.",
		[RESULT_OUTSIDE] = "Keep the entrance free, or customers cannot come in.",
		[RESULT_IN_USE] = "Someone is busy with it. Try again when they are done.",
		[RESULT_NOT_NEEDED] = "It does not need that.",
		[RESULT_LIMIT] = "That is as far as it goes.",
		[RESULT_CLOSED] = "The game is over.",
	};

	say(game, result == RESULT_DONE ? done : reasons[result]);
}

/* -- Starting -------------------------------------------------------------------------------- */

static void set_up_demo(struct cafe *demo)
{
	static const enum item rows[] = { ITEM_OFFICE_PC, ITEM_GAMING_PC, ITEM_PRO_PC };

	cafe_new(demo, 7);
	demo->cash_cents = 1000000 * 100;
	cafe_expand(demo);
	cafe_expand(demo);
	for (int row = 0; row < 3; row++) {
		for (int x = 1; x < 10; x++)
			cafe_buy(demo, x, 1 + row * 2, rows[(x + row) % 3]);
	}
	cafe_buy(demo, 11, 1, ITEM_AIR_CONDITIONER);
	cafe_buy(demo, 11, 5, ITEM_AIR_CONDITIONER);
	cafe_buy(demo, 10, 7, ITEM_SNACK_BAR);
	cafe_buy(demo, 2, 7, ITEM_SOFA);
	cafe_buy(demo, 3, 7, ITEM_SOFA);
	cafe_buy(demo, 6, 7, ITEM_PLANT);
	cafe_buy(demo, 11, 7, ITEM_PLANT);
	cafe_hire(demo);
	cafe_hire(demo);
	demo->reputation = REPUTATION_FULL;
	while (demo->minute < 19 * 60)
		cafe_tick(demo);
}

static void open_screen(struct game *game, enum screen screen)
{
	game->screen = screen;
	game->popup = POPUP_NONE;
	game->choice = 0;
	TRACE("screen", screen);
}

static void start_game(struct game *game)
{
	cafe_new(&game->cafe, (uint32_t)game->now * 2654435761u + 1);
	game->cursor_x = 2;
	game->cursor_y = 2;
	game->speed = SPEED_NORMAL;
	game->unpaused_speed = SPEED_NORMAL;
	game->minutes_owed = 0;
	game->message[0] = '\0';
	game->page = 0;
	game->intro_returns_to = SCREEN_PLAY;
	open_screen(game, SCREEN_INTRO);
}

/* -- Keys ------------------------------------------------------------------------------------ */

static bool pressed(const struct game *game, enum platform_key key)
{
	return input_was_pressed(&game->input, key);
}

static void move_choice(struct game *game, int count)
{
	if (pressed(game, KEY_UP))
		game->choice = (game->choice + count - 1) % count;
	if (pressed(game, KEY_DOWN))
		game->choice = (game->choice + 1) % count;
}

static void update_title(struct game *game)
{
	move_choice(game, TITLE_CHOICES);
	if (pressed(game, KEY_ESCAPE)) {
		open_screen(game, SCREEN_QUIT);
	} else if (pressed(game, KEY_ENTER)) {
		if (game->choice == TITLE_NEW) {
			start_game(game);
		} else if (game->choice == TITLE_HELP) {
			game->page = 0;
			game->intro_returns_to = SCREEN_TITLE;
			open_screen(game, SCREEN_INTRO);
		} else {
			open_screen(game, SCREEN_QUIT);
		}
	}
}

static void update_intro(struct game *game)
{
	if (pressed(game, KEY_LEFT) && game->page > 0)
		game->page--;
	if (pressed(game, KEY_ENTER) || pressed(game, KEY_RIGHT) || pressed(game, ' '))
		game->page++;
	if (pressed(game, KEY_ESCAPE) || game->page >= INTRO_PAGES) {
		game->page = 0;
		open_screen(game, game->intro_returns_to);
	}
}

static void list_actions(struct game *game)
{
	const struct machine *machine = &game->cafe.floor[game->cursor_y][game->cursor_x];

	game->action_count = 0;
	if (is_machine(machine->item))
		game->actions[game->action_count++] = ACTION_REPAIR;
	if (cafe_upgrade_cents(machine->item))
		game->actions[game->action_count++] = ACTION_UPGRADE;
	game->actions[game->action_count++] = ACTION_SELL;
	game->actions[game->action_count++] = ACTION_CLOSE;
}

static void open_popup(struct game *game, enum popup popup)
{
	game->popup = popup;
	game->choice = 0;
}

static void choose_tile(struct game *game)
{
	const struct cafe *cafe = &game->cafe;

	if (cafe_is_entrance(cafe, game->cursor_x, game->cursor_y)) {
		report(game, RESULT_OUTSIDE, "");
	} else if (cafe->floor[game->cursor_y][game->cursor_x].item == ITEM_NONE) {
		open_popup(game, POPUP_BUILD);
	} else {
		list_actions(game);
		open_popup(game, POPUP_ITEM);
	}
}

static void repair_here(struct game *game)
{
	report(game, cafe_repair(&game->cafe, game->cursor_x, game->cursor_y),
	       "Work has started. It takes a little while.");
}

static void move_cursor(struct game *game)
{
	int width = cafe_width(&game->cafe);
	int depth = cafe_depth(&game->cafe);

	/* Up and Down follow the screen: up is towards the back wall on the right. */
	if (pressed(game, KEY_UP) && game->cursor_y > 0)
		game->cursor_y--;
	if (pressed(game, KEY_DOWN) && game->cursor_y < depth - 1)
		game->cursor_y++;
	if (pressed(game, KEY_LEFT) && game->cursor_x > 0)
		game->cursor_x--;
	if (pressed(game, KEY_RIGHT) && game->cursor_x < width - 1)
		game->cursor_x++;
}

static void change_speed(struct game *game)
{
	if (pressed(game, ' ')) {
		if (game->speed != SPEED_PAUSED)
			game->unpaused_speed = game->speed;
		game->speed = game->speed == SPEED_PAUSED ? game->unpaused_speed : SPEED_PAUSED;
	}
	if (pressed(game, KEY_TAB))
		game->speed = game->speed >= SPEED_FASTEST ? SPEED_NORMAL : game->speed + 1;
}

static void update_floor(struct game *game)
{
	move_cursor(game);
	change_speed(game);
	if (pressed(game, KEY_ENTER))
		choose_tile(game);
	else if (pressed(game, 'r'))
		repair_here(game);
	else if (pressed(game, 'p'))
		open_popup(game, POPUP_PRICES);
	else if (pressed(game, 't'))
		open_popup(game, POPUP_STAFF);
	else if (pressed(game, 'e'))
		open_popup(game, POPUP_EXPAND);
	else if (pressed(game, KEY_ESCAPE))
		open_popup(game, POPUP_MENU);
	else if (pressed(game, 'h') || pressed(game, KEY_F1)) {
		game->page = 0;
		game->intro_returns_to = SCREEN_PLAY;
		open_screen(game, SCREEN_INTRO);
	}
}

static void update_build(struct game *game)
{
	enum item item = (enum item)(game->choice + 1);

	move_choice(game, ITEM_KINDS - 1);
	if (pressed(game, KEY_ESCAPE)) {
		game->popup = POPUP_NONE;
	} else if (pressed(game, KEY_ENTER)) {
		enum result result = cafe_buy(&game->cafe, game->cursor_x, game->cursor_y, item);
		struct text done;

		text_clear(&done);
		text_add(&done, "Bought: ");
		text_add(&done, item_infos[item].name);
		text_add_char(&done, '.');
		report(game, result, done.chars);
		if (result == RESULT_DONE)
			game->popup = POPUP_NONE;
		TRACE("buy", result == RESULT_DONE ? (int)item : -(int)result);
	}
}

static void update_item(struct game *game)
{
	enum item_action action = game->actions[game->choice];

	move_choice(game, game->action_count);
	if (pressed(game, KEY_ESCAPE)) {
		game->popup = POPUP_NONE;
		return;
	}
	if (!pressed(game, KEY_ENTER))
		return;
	game->popup = POPUP_NONE;
	if (action == ACTION_REPAIR)
		repair_here(game);
	else if (action == ACTION_UPGRADE)
		report(game, cafe_upgrade(&game->cafe, game->cursor_x, game->cursor_y), "Upgraded.");
	else if (action == ACTION_SELL)
		report(game, cafe_sell(&game->cafe, game->cursor_x, game->cursor_y), "Sold.");
}

static void update_prices(struct game *game)
{
	enum tier tier = (enum tier)game->choice;
	int32_t price = game->cafe.prices_cents[tier];

	move_choice(game, TIERS);
	if (pressed(game, KEY_LEFT))
		report(game, cafe_set_price(&game->cafe, tier, price - PRICE_STEP_CENTS), "Price lowered.");
	if (pressed(game, KEY_RIGHT))
		report(game, cafe_set_price(&game->cafe, tier, price + PRICE_STEP_CENTS), "Price raised.");
	if (pressed(game, KEY_ESCAPE) || pressed(game, KEY_ENTER))
		game->popup = POPUP_NONE;
}

static void update_staff(struct game *game)
{
	if (pressed(game, KEY_LEFT))
		report(game, cafe_dismiss(&game->cafe), "A technician has left.");
	if (pressed(game, KEY_RIGHT))
		report(game, cafe_hire(&game->cafe), "A technician has joined.");
	if (pressed(game, KEY_ESCAPE) || pressed(game, KEY_ENTER))
		game->popup = POPUP_NONE;
}

static void update_expand(struct game *game)
{
	if (pressed(game, KEY_ESCAPE)) {
		game->popup = POPUP_NONE;
	} else if (pressed(game, KEY_ENTER)) {
		game->popup = POPUP_NONE;
		if (game->cafe.venue < VENUES - 1) {
			report(game, cafe_expand(&game->cafe), "Welcome to your new place!");
			TRACE("venue", game->cafe.venue);
		}
	}
}

static void update_report(struct game *game)
{
	if (!pressed(game, KEY_ENTER))
		return;
	game->popup = POPUP_NONE;
	if (game->cafe.outcome != OUTCOME_PLAYING) {
		TRACE("outcome", game->cafe.outcome);
		open_screen(game, SCREEN_END);
		return;
	}
	cafe_next_day(&game->cafe);
}

static void update_menu(struct game *game)
{
	move_choice(game, MENU_CHOICES);
	if (pressed(game, KEY_ESCAPE)) {
		game->popup = POPUP_NONE;
	} else if (pressed(game, KEY_ENTER)) {
		if (game->choice == MENU_RESUME) {
			game->popup = POPUP_NONE;
		} else if (game->choice == MENU_HELP) {
			game->page = 0;
			game->intro_returns_to = SCREEN_PLAY;
			open_screen(game, SCREEN_INTRO);
		} else {
			open_screen(game, SCREEN_TITLE);
		}
	}
}

static void update_play(struct game *game)
{
	enum popup popup = game->popup;

	if (popup == POPUP_NONE)
		update_floor(game);
	else if (popup == POPUP_BUILD)
		update_build(game);
	else if (popup == POPUP_ITEM)
		update_item(game);
	else if (popup == POPUP_PRICES)
		update_prices(game);
	else if (popup == POPUP_STAFF)
		update_staff(game);
	else if (popup == POPUP_EXPAND)
		update_expand(game);
	else if (popup == POPUP_REPORT)
		update_report(game);
	else if (popup == POPUP_MENU)
		update_menu(game);
}

/* -- Time ------------------------------------------------------------------------------------ */

/* The cafe's clock runs only while nothing is open on top of the floor. */
static void run_cafe(struct game *game, uint64_t elapsed_ms)
{
	if (game->screen != SCREEN_PLAY || game->popup != POPUP_NONE)
		return;
	game->minutes_owed += elapsed_ms * minutes_per_second[game->speed];
	while (game->minutes_owed >= 1000 && !game->cafe.day_over) {
		game->minutes_owed -= 1000;
		cafe_tick(&game->cafe);
	}
	if (!game->cafe.day_over)
		return;
	game->minutes_owed = 0;
	TRACE("day", game->cafe.day);
	TRACE("cash", game->cafe.cash_cents / 100);
	open_popup(game, POPUP_REPORT);
}

static void run_demo(struct game *game)
{
	if (game->screen != SCREEN_TITLE && game->screen != SCREEN_INTRO)
		return;
	if (game->frame % 3 == 0)
		cafe_tick(&game->demo);
	if (game->demo.day_over) {
		cafe_next_day(&game->demo);
		while (game->demo.minute < 17 * 60)
			cafe_tick(&game->demo);
	}
}

/* -- Frames ---------------------------------------------------------------------------------- */

static void draw_play(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;

	fill_rect(canvas, 0, TOP_BAR_HEIGHT, FLOOR_AREA_WIDTH, SCREEN_HEIGHT - TOP_BAR_HEIGHT, 0x0b0f11);
	draw_floor(canvas, &game->art, &game->cafe, FLOOR_AREA_WIDTH / 2, game->cursor_x, game->cursor_y,
		   game->frame);
	draw_top_bar(game);
	draw_side_panel(game);
	draw_bottom_bar(game);
	draw_popup(game);
}

static void draw(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;

	if (game->screen == SCREEN_PLAY) {
		draw_play(game);
		return;
	}
	fill_rect(canvas, 0, 0, canvas->width, canvas->height, 0x0b0f11);
	if (game->screen == SCREEN_END || game->intro_returns_to == SCREEN_PLAY)
		draw_floor(canvas, &game->art, &game->cafe, canvas->width / 2, -1, -1, game->frame);
	else
		draw_floor(canvas, &game->art, &game->demo, canvas->width / 2, -1, -1, game->frame);
	if (game->screen == SCREEN_TITLE)
		draw_title_screen(game);
	else if (game->screen == SCREEN_INTRO)
		draw_intro(game);
	else if (game->screen == SCREEN_END)
		draw_end_screen(game);
}

static void update(struct game *game, uint64_t elapsed_ms)
{
	if (game->screen == SCREEN_TITLE)
		update_title(game);
	else if (game->screen == SCREEN_INTRO)
		update_intro(game);
	else if (game->screen == SCREEN_PLAY)
		update_play(game);
	else if (game->screen == SCREEN_END && pressed(game, KEY_ENTER))
		open_screen(game, SCREEN_TITLE);
	run_cafe(game, elapsed_ms);
	run_demo(game);
}

static void show_loading(const struct canvas *canvas)
{
	fill_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND);
	draw_text_centred(canvas, &font_heading, canvas->width / 2, canvas->height / 2, COLOUR_MUTED,
			  "Opening the doors...");
	platform_present();
}

static void open_game(struct game *game)
{
	struct platform_screen screen;

	if (!platform_open_screen(&screen, SCREEN_WIDTH, SCREEN_HEIGHT))
		platform_fail("LAN Lounge needs a graphical screen, and this computer has none.");
	game->canvas.pixels = screen.pixels;
	game->canvas.width = (int)screen.width;
	game->canvas.height = (int)screen.height;
	show_loading(&game->canvas);
	art_load(&game->art);
	set_up_demo(&game->demo);
	open_screen(game, SCREEN_TITLE);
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
		game->frame++;
		input_update(&game->input, game->now);
		update(game, elapsed);
		draw(game);
		platform_present();
		elapsed = platform_milliseconds() - game->now;
		if (elapsed < FRAME_MS)
			platform_sleep((unsigned int)(FRAME_MS - elapsed));
	}
}
