/* The bars around the floor, the side panel, the pop-up windows and the full-screen pages. */

#include "game.h"

#include "text.h"

#define GOOD 0x7bc96f
#define BAD 0xe5484d
#define POPUP_WIDTH 340
#define ROW_HEIGHT 28
#define PADDING 18

static const char *const weekdays[7] = { "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun" };
static const char *const speed_names[SPEEDS] = { "Paused", "Speed 1x", "Speed 2x", "Speed 4x" };

static void text_add_price(struct text *text, int32_t cents)
{
	text_add_char(text, '$');
	text_add_int(text, cents / 100);
	text_add_char(text, '.');
	text_add_padded(text, cents % 100, 2);
}

static void text_add_clock(struct text *text, int minute)
{
	text_add_padded(text, minute / 60 % 24, 2);
	text_add_char(text, ':');
	text_add_padded(text, minute % 60, 2);
}

/* -- Bars ---------------------------------------------------------------------------------- */

static void draw_reputation(const struct canvas *canvas, int x, int baseline, int32_t reputation)
{
	draw_text(canvas, &font_small, x, baseline, COLOUR_MUTED, "Reputation");
	for (int i = 0; i < 5; i++) {
		int32_t filled = reputation - i * (REPUTATION_FULL / 5);
		int centre = x + 72 + i * 14;

		fill_circle(canvas, centre, baseline - 4, 5, COLOUR_LINE, OPAQUE);
		if (filled >= REPUTATION_FULL / 10)
			fill_circle(canvas, centre, baseline - 4, filled >= REPUTATION_FULL / 5 ? 5 : 3,
				    COLOUR_ACCENT, OPAQUE);
	}
}

void draw_top_bar(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	struct text text;

	fill_rect(canvas, 0, 0, canvas->width, TOP_BAR_HEIGHT, COLOUR_PANEL);
	fill_rect(canvas, 0, TOP_BAR_HEIGHT - 1, canvas->width, 1, COLOUR_LINE);
	text_clear(&text);
	text_add_cents(&text, cafe->cash_cents);
	draw_text(canvas, &font_heading, 14, 27, cafe->cash_cents < 0 ? BAD : GOOD, text.chars);
	text_clear(&text);
	text_add(&text, "Day ");
	text_add_int(&text, cafe->day);
	text_add(&text, " of ");
	text_add_int(&text, LAST_DAY);
	text_add(&text, "   ");
	text_add(&text, weekdays[(cafe->day - 1) % 7]);
	text_add(&text, " ");
	text_add_clock(&text, cafe->minute);
	draw_text(canvas, &font_body, 130, 25, COLOUR_TEXT, text.chars);
	draw_reputation(canvas, 330, 24, cafe->reputation);
	draw_text_right(canvas, &font_small, canvas->width - 14, 24,
			game->speed == SPEED_PAUSED ? COLOUR_ACCENT : COLOUR_MUTED, speed_names[game->speed]);
}

void draw_bottom_bar(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	int top = canvas->height - BOTTOM_BAR_HEIGHT;
	bool fresh = game->message[0] && game->now < game->message_until;

	fill_rect(canvas, 0, top, canvas->width, BOTTOM_BAR_HEIGHT, COLOUR_PANEL);
	fill_rect(canvas, 0, top, canvas->width, 1, COLOUR_LINE);
	if (fresh)
		draw_text(canvas, &font_body, 14, top + 20, COLOUR_ACCENT, game->message);
	else if (game->cafe.note_count)
		draw_text(canvas, &font_body, 14, top + 20, COLOUR_TEXT, game->cafe.notes[0]);
	draw_text(canvas, &font_small, 14, top + 39, COLOUR_MUTED,
		  "Arrows move   Enter build or open   R repair   P prices   T technicians   "
		  "E move   Space pause   Tab speed   Esc menu");
}

/* -- Side panel ---------------------------------------------------------------------------- */

static const char *machine_state_name(const struct machine *machine)
{
	static const char *const names[] = { "Free", "In use", "Broken down", "Being repaired" };

	return names[machine->state];
}

static void draw_bar(const struct canvas *canvas, int x, int y, int width, int32_t part, int32_t whole,
		     uint32_t colour)
{
	int filled = whole > 0 ? (int)((int64_t)width * (part < 0 ? 0 : part > whole ? whole : part) / whole) : 0;

	fill_rounded(canvas, x, y, width, 6, 3, COLOUR_LINE, OPAQUE);
	if (filled > 0)
		fill_rounded(canvas, x, y, filled, 6, 3, colour, OPAQUE);
}

/* What is under the cursor. Returns the baseline below it. */
static int draw_selection(const struct game *game, int x, int baseline)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	const struct machine *machine = &cafe->floor[game->cursor_y][game->cursor_x];
	struct text text;

	if (cafe_is_entrance(cafe, game->cursor_x, game->cursor_y)) {
		draw_text(canvas, &font_heading, x, baseline, COLOUR_TEXT, "Entrance");
		return draw_paragraph(canvas, &font_small, x, baseline + 20, PANEL_WIDTH - 32, 16, COLOUR_MUTED,
				      "Customers come in here. Keep it clear.");
	}
	if (machine->item == ITEM_NONE) {
		draw_text(canvas, &font_heading, x, baseline, COLOUR_TEXT, "Empty floor");
		return draw_paragraph(canvas, &font_small, x, baseline + 20, PANEL_WIDTH - 32, 16, COLOUR_MUTED,
				      "Press Enter to build something here.");
	}
	draw_text(canvas, &font_heading, x, baseline, COLOUR_TEXT, item_infos[machine->item].name);
	baseline += 20;
	if (!is_machine(machine->item))
		return draw_paragraph(canvas, &font_small, x, baseline, PANEL_WIDTH - 32, 16, COLOUR_MUTED,
				      item_infos[machine->item].about);
	text_clear(&text);
	text_add(&text, machine_state_name(machine));
	text_add(&text, cafe_is_cooled(cafe, game->cursor_x, game->cursor_y) ? ", cooled" : "");
	draw_text(canvas, &font_body, x, baseline, machine->state == MACHINE_BROKEN ? BAD : COLOUR_MUTED,
		  text.chars);
	text_clear(&text);
	text_add_int(&text, machine->condition / 10);
	text_add(&text, "% fit");
	draw_text_right(canvas, &font_small, x + PANEL_WIDTH - 32, baseline + 18, COLOUR_MUTED, text.chars);
	draw_bar(canvas, x, baseline + 10, PANEL_WIDTH - 80, machine->condition, CONDITION_FULL,
		 machine->condition > 500 ? GOOD : machine->condition > 250 ? COLOUR_ACCENT : BAD);
	return baseline + 36;
}

static void draw_today(const struct game *game, int x, int baseline)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	struct text text;

	draw_text(canvas, &font_small, x, baseline, COLOUR_MUTED, "TODAY");
	text_clear(&text);
	text_add_int(&text, cafe_count_playing(cafe));
	text_add(&text, " playing, ");
	text_add_int(&text, cafe_count_waiting(cafe));
	text_add(&text, " waiting");
	draw_text(canvas, &font_body, x, baseline + 20, COLOUR_TEXT, text.chars);
	text_clear(&text);
	text_add(&text, "Takings ");
	text_add_cents(&text, cafe->today.play_cents + cafe->today.snack_cents);
	draw_text(canvas, &font_body, x, baseline + 40, COLOUR_TEXT, text.chars);
	text_clear(&text);
	text_add_int(&text, cafe->today.served);
	text_add(&text, " served, ");
	text_add_int(&text, cafe->today.turned_away);
	text_add(&text, " turned away");
	draw_text(canvas, &font_small, x, baseline + 58, COLOUR_MUTED, text.chars);
}

static void draw_goal(const struct game *game, int x, int baseline)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	struct text text;

	draw_text(canvas, &font_small, x, baseline, COLOUR_MUTED, "GOAL");
	text_clear(&text);
	text_add(&text, venue_infos[VENUES - 1].name);
	text_add(&text, " and ");
	text_add_cents(&text, GOAL_CENTS);
	draw_text(canvas, &font_body, x, baseline + 20, COLOUR_TEXT, text.chars);
	text_clear(&text);
	text_add(&text, "Now: ");
	text_add(&text, venue_infos[cafe->venue].name);
	draw_text(canvas, &font_small, x, baseline + 38, COLOUR_MUTED, text.chars);
	for (int venue = 0; venue < VENUES; venue++)
		fill_rounded(canvas, x + venue * 56, baseline + 46, 50, 6, 3,
			     venue <= cafe->venue ? COLOUR_ACCENT : COLOUR_LINE, OPAQUE);
	draw_bar(canvas, x, baseline + 58, PANEL_WIDTH - 32, (int32_t)(cafe->cash_cents / 100), GOAL_CENTS / 100,
		 GOOD);
}

void draw_side_panel(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	int left = SCREEN_WIDTH - PANEL_WIDTH;
	int x = left + 16;
	int height = SCREEN_HEIGHT - TOP_BAR_HEIGHT - BOTTOM_BAR_HEIGHT;

	fill_rect(canvas, left, TOP_BAR_HEIGHT, PANEL_WIDTH, height, COLOUR_BACKGROUND);
	fill_rect(canvas, left, TOP_BAR_HEIGHT, 1, height, COLOUR_LINE);
	draw_selection(game, x, TOP_BAR_HEIGHT + 28);
	fill_rect(canvas, x, TOP_BAR_HEIGHT + 104, PANEL_WIDTH - 32, 1, COLOUR_LINE);
	draw_today(game, x, TOP_BAR_HEIGHT + 126);
	fill_rect(canvas, x, TOP_BAR_HEIGHT + 196, PANEL_WIDTH - 32, 1, COLOUR_LINE);
	draw_goal(game, x, TOP_BAR_HEIGHT + 218);
	if (cafe->event != EVENT_NONE) {
		fill_rounded(canvas, x - 6, TOP_BAR_HEIGHT + 284, PANEL_WIDTH - 20, 24, 8, COLOUR_SELECTED, OPAQUE);
		draw_text(canvas, &font_small, x, TOP_BAR_HEIGHT + 300, COLOUR_ACCENT, event_names[cafe->event]);
	}
}

/* -- Pop-ups ------------------------------------------------------------------------------- */

struct window {
	int x;
	int y;
	int width;
	int height;
};

static struct window open_window(const struct canvas *canvas, int height, const char *title)
{
	struct window window = { (FLOOR_AREA_WIDTH - POPUP_WIDTH) / 2,
				 TOP_BAR_HEIGHT + (SCREEN_HEIGHT - TOP_BAR_HEIGHT - BOTTOM_BAR_HEIGHT - height) / 2,
				 POPUP_WIDTH, height };

	tint_rect(canvas, 0, TOP_BAR_HEIGHT, FLOOR_AREA_WIDTH, SCREEN_HEIGHT - TOP_BAR_HEIGHT - BOTTOM_BAR_HEIGHT,
		  0x000000, 110);
	fill_rounded(canvas, window.x, window.y, window.width, window.height, 14, COLOUR_PANEL, 245);
	outline_rounded(canvas, window.x, window.y, window.width, window.height, 14, COLOUR_LINE, OPAQUE);
	draw_text(canvas, &font_heading, window.x + PADDING, window.y + 34, COLOUR_TEXT, title);
	return window;
}

/* One line of a list: a label on the left and a value on the right. */
static void draw_row(const struct canvas *canvas, const struct window *window, int index, int top,
		     bool chosen, bool usable, const char *label, const char *value)
{
	int y = top + index * ROW_HEIGHT;
	uint32_t colour = !usable ? COLOUR_MUTED : chosen ? COLOUR_ACCENT : COLOUR_TEXT;

	if (chosen)
		fill_rounded(canvas, window->x + 10, y, window->width - 20, ROW_HEIGHT - 2, 8, COLOUR_SELECTED, OPAQUE);
	draw_text(canvas, &font_body, window->x + PADDING, y + 18, colour, label);
	if (value)
		draw_text_right(canvas, &font_body, window->x + window->width - PADDING, y + 18, colour, value);
}

static void draw_build(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	struct window window = open_window(canvas, 300, "Build here");
	int top = window.y + 48;

	for (int item = ITEM_NONE + 1; item < ITEM_KINDS; item++) {
		struct text price;

		text_clear(&price);
		text_add_cents(&price, item_infos[item].price_cents);
		draw_row(canvas, &window, item - 1, top, game->choice == item - 1,
			 game->cafe.cash_cents >= item_infos[item].price_cents, item_infos[item].name, price.chars);
	}
	draw_paragraph(canvas, &font_small, window.x + PADDING, top + (ITEM_KINDS - 1) * ROW_HEIGHT + 20,
		       window.width - 2 * PADDING, 16, COLOUR_MUTED, item_infos[game->choice + 1].about);
}

static void action_label(const struct game *game, enum item_action action, struct text *label,
			 struct text *value)
{
	const struct machine *machine = &game->cafe.floor[game->cursor_y][game->cursor_x];

	text_clear(label);
	text_clear(value);
	if (action == ACTION_REPAIR) {
		text_add(label, machine->state == MACHINE_BROKEN ? "Repair" : "Service");
		text_add_cents(value, cafe_repair_cents(machine));
	} else if (action == ACTION_UPGRADE) {
		text_add(label, "Upgrade to ");
		text_add(label, item_infos[machine->item + 1].name);
		text_add_cents(value, cafe_upgrade_cents(machine->item));
	} else if (action == ACTION_SELL) {
		text_add(label, "Sell");
		text_add_char(value, '+');
		text_add_cents(value, cafe_resale_cents(machine->item));
	} else {
		text_add(label, "Close");
	}
}

static void draw_item(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct machine *machine = &game->cafe.floor[game->cursor_y][game->cursor_x];
	struct window window = open_window(canvas, 124 + game->action_count * ROW_HEIGHT,
					   item_infos[machine->item].name);
	int top = window.y + 64 + 26;

	draw_paragraph(canvas, &font_small, window.x + PADDING, window.y + 56, window.width - 2 * PADDING, 16,
		       COLOUR_MUTED, item_infos[machine->item].about);
	for (int i = 0; i < game->action_count; i++) {
		struct text label;
		struct text value;

		action_label(game, game->actions[i], &label, &value);
		draw_row(canvas, &window, i, top, game->choice == i, true, label.chars, value.chars);
	}
}

static void draw_prices(const struct game *game)
{
	static const char *const tier_names[TIERS] = { "Office PC", "Gaming PC", "Pro rig" };
	static const char *const kind_names[CUSTOMER_KINDS] = { "Casual visitors", "Gamers", "Pros" };
	const struct canvas *canvas = &game->canvas;
	struct window window = open_window(canvas, 276, "Prices per hour");
	int top = window.y + 48;
	int baseline = top + TIERS * ROW_HEIGHT + 22;

	for (int tier = 0; tier < TIERS; tier++) {
		struct text value;

		text_clear(&value);
		text_add(&value, "<  ");
		text_add_price(&value, game->cafe.prices_cents[tier]);
		text_add(&value, "  >");
		draw_row(canvas, &window, tier, top, game->choice == tier, true, tier_names[tier], value.chars);
	}
	draw_text(canvas, &font_small, window.x + PADDING, baseline, COLOUR_MUTED, "Most people will pay up to:");
	for (int kind = 0; kind < CUSTOMER_KINDS; kind++) {
		struct text range;
		int32_t low;
		int32_t high;

		cafe_budget_range((enum customer_kind)kind, &low, &high);
		text_clear(&range);
		text_add_price(&range, low);
		text_add(&range, " to ");
		text_add_price(&range, high);
		draw_text(canvas, &font_small, window.x + PADDING, baseline + 20 + kind * 18, COLOUR_TEXT,
			  kind_names[kind]);
		draw_text_right(canvas, &font_small, window.x + window.width - PADDING, baseline + 20 + kind * 18,
				COLOUR_TEXT, range.chars);
	}
	draw_text(canvas, &font_small, window.x + PADDING, baseline + 82, COLOUR_MUTED,
		  "Up and Down choose, Left and Right change.");
}

static void draw_staff(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	struct window window = open_window(canvas, 196, "Technicians");
	struct text value;
	struct text about;

	text_clear(&value);
	text_add(&value, "<  ");
	text_add_int(&value, game->cafe.technicians);
	text_add(&value, "  >");
	draw_row(canvas, &window, 0, window.y + 48, true, true, "On the team", value.chars);
	text_clear(&about);
	text_add(&about, "Each costs ");
	text_add_cents(&about, TECHNICIAN_WAGE_CENTS);
	text_add(&about, " a day. They repair broken machines and service worn ones by themselves.");
	draw_paragraph(canvas, &font_small, window.x + PADDING, window.y + 100, window.width - 2 * PADDING, 16,
		       COLOUR_MUTED, about.chars);
	draw_paragraph(canvas, &font_small, window.x + PADDING, window.y + 150, window.width - 2 * PADDING, 16,
		       COLOUR_MUTED, "You still pay for parts. Left and Right hire or let go.");
}

static void draw_expand(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	struct text title;
	struct text about;
	const struct venue_info *next;
	struct window window;

	if (cafe->venue == VENUES - 1) {
		window = open_window(canvas, 110, "The Grand hall is yours");
		draw_paragraph(canvas, &font_small, window.x + PADDING, window.y + 60, window.width - 2 * PADDING, 16,
			       COLOUR_MUTED, "There is no bigger place in town. Press Enter.");
		return;
	}
	next = &venue_infos[cafe->venue + 1];
	text_clear(&title);
	text_add(&title, "Move to the ");
	text_add(&title, next->name);
	window = open_window(canvas, 166, title.chars);
	text_clear(&about);
	text_add(&about, "A ");
	text_add_int(&about, next->width);
	text_add(&about, " by ");
	text_add_int(&about, next->depth);
	text_add(&about, " floor where more people walk by. Moving costs ");
	text_add_cents(&about, next->cost_cents);
	text_add(&about, " and the rent is ");
	text_add_cents(&about, next->rent_cents);
	text_add(&about, " a day. Everything you own comes along.");
	draw_paragraph(canvas, &font_small, window.x + PADDING, window.y + 60, window.width - 2 * PADDING, 16,
		       COLOUR_MUTED, about.chars);
	if (cafe->cash_cents < next->cost_cents) {
		text_clear(&about);
		text_add(&about, "You need ");
		text_add_cents(&about, next->cost_cents - cafe->cash_cents);
		text_add(&about, " more.");
		draw_text(canvas, &font_body, window.x + PADDING, window.y + 140, BAD, about.chars);
	} else {
		draw_text(canvas, &font_body, window.x + PADDING, window.y + 140, COLOUR_ACCENT,
			  "Enter moves, Esc stays.");
	}
}

static void report_line(const struct canvas *canvas, const struct window *window, int line, const char *label,
			int64_t cents, bool cost)
{
	struct text value;
	int baseline = window->y + 66 + line * 19;

	text_clear(&value);
	if (cost && cents)
		text_add_char(&value, '-');
	text_add_cents(&value, cents);
	draw_text(canvas, &font_body, window->x + PADDING, baseline, COLOUR_MUTED, label);
	draw_text_right(canvas, &font_body, window->x + window->width - PADDING, baseline,
			cost && cents ? COLOUR_TEXT : cents ? GOOD : COLOUR_MUTED, value.chars);
}

static void draw_report(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	const struct day_report *day = &cafe->last_day;
	int64_t total = day->play_cents + day->snack_cents - day->rent_cents - day->power_cents -
			day->wage_cents - day->parts_cents - day->interest_cents;
	struct text title;
	struct text value;
	struct window window;

	text_clear(&title);
	text_add(&title, "Day ");
	text_add_int(&title, cafe->day);
	text_add(&title, " is over");
	window = open_window(canvas, 290, title.chars);
	report_line(canvas, &window, 0, "Play time", day->play_cents, false);
	report_line(canvas, &window, 1, "Snacks", day->snack_cents, false);
	report_line(canvas, &window, 2, "Rent", day->rent_cents, true);
	report_line(canvas, &window, 3, "Power", day->power_cents, true);
	report_line(canvas, &window, 4, "Technicians", day->wage_cents, true);
	report_line(canvas, &window, 5, "Parts", day->parts_cents, true);
	report_line(canvas, &window, 6, "Interest on debt", day->interest_cents, true);
	fill_rect(canvas, window.x + PADDING, window.y + 66 + 6 * 19 + 8, window.width - 2 * PADDING, 1, COLOUR_LINE);
	text_clear(&value);
	if (total >= 0)
		text_add_char(&value, '+');
	text_add_cents(&value, total);
	draw_text(canvas, &font_heading, window.x + PADDING, window.y + 66 + 8 * 19, COLOUR_TEXT, "Today");
	draw_text_right(canvas, &font_heading, window.x + window.width - PADDING, window.y + 66 + 8 * 19,
			total >= 0 ? GOOD : BAD, value.chars);
	text_clear(&value);
	text_add_int(&value, day->served);
	text_add(&value, " served, ");
	text_add_int(&value, day->turned_away);
	text_add(&value, " turned away, ");
	text_add_int(&value, day->breakdowns);
	text_add(&value, day->breakdowns == 1 ? " breakdown" : " breakdowns");
	draw_text(canvas, &font_small, window.x + PADDING, window.y + 66 + 9 * 19 + 4, COLOUR_MUTED, value.chars);
	draw_text(canvas, &font_body, window.x + PADDING, window.y + window.height - 18, COLOUR_ACCENT,
		  "Press Enter to open tomorrow");
}

static void draw_menu(const struct game *game)
{
	static const char *const choices[MENU_CHOICES] = { "Carry on", "How to play", "Leave the game" };
	const struct canvas *canvas = &game->canvas;
	struct window window = open_window(canvas, 64 + MENU_CHOICES * ROW_HEIGHT, "Paused");

	for (int i = 0; i < MENU_CHOICES; i++)
		draw_row(canvas, &window, i, window.y + 48, game->choice == i, true, choices[i], NULL);
}

void draw_popup(const struct game *game)
{
	if (game->popup == POPUP_BUILD)
		draw_build(game);
	else if (game->popup == POPUP_ITEM)
		draw_item(game);
	else if (game->popup == POPUP_PRICES)
		draw_prices(game);
	else if (game->popup == POPUP_STAFF)
		draw_staff(game);
	else if (game->popup == POPUP_EXPAND)
		draw_expand(game);
	else if (game->popup == POPUP_REPORT)
		draw_report(game);
	else if (game->popup == POPUP_MENU)
		draw_menu(game);
}

/* -- Full-screen pages --------------------------------------------------------------------- */

static const struct {
	const char *heading;
	const char *body;
} intro_pages[INTRO_PAGES] = {
	{ "Welcome to LAN Lounge",
	  "You run a small cyber cafe. People pay by the hour to play on your PCs.\n\n"
	  "Grow it from a back room into the Grand hall, and have $10,000 in the bank, within 60 days." },
	{ "Machines",
	  "Casual visitors use any PC. Gamers want a Gaming PC or better, and pros only sit at a Pro rig.\n\n"
	  "Machines wear out as people use them and break down if nobody looks after them. Select one and "
	  "press R to repair or service it, or hire technicians to do it for you. Air conditioning halves "
	  "the wear." },
	{ "Money",
	  "Every night you pay rent, power, wages and parts. If you owe the bank more than $2,000 at "
	  "closing time, it shuts the cafe.\n\n"
	  "Press P to set prices: too dear and people walk away, too cheap and you lose money. After school "
	  "and in the evening are the rush hours, and weekends are busier." },
	{ "Keys",
	  "Arrows move around the floor. Enter builds on an empty tile or opens what is there.\n"
	  "R repairs   P prices   T technicians   E bigger venue\n"
	  "Space pauses   Tab changes the speed   Esc opens the menu\n\n"
	  "Time stops while a window is open, so take your time." },
};

void draw_intro(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	int x = 90;
	int width = canvas->width - 2 * x;

	tint_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND, 215);
	fill_rounded(canvas, x - 30, 50, width + 60, 300, 18, COLOUR_PANEL, 240);
	outline_rounded(canvas, x - 30, 50, width + 60, 300, 18, COLOUR_LINE, OPAQUE);
	draw_text(canvas, &font_big, x, 100, COLOUR_TEXT, intro_pages[game->page].heading);
	draw_paragraph(canvas, &font_body, x, 136, width, 22, COLOUR_TEXT, intro_pages[game->page].body);
	for (int i = 0; i < INTRO_PAGES; i++)
		fill_circle(canvas, canvas->width / 2 - (INTRO_PAGES - 1) * 9 + i * 18, 326, 4,
			    i == game->page ? COLOUR_ACCENT : COLOUR_LINE, OPAQUE);
	draw_text_centred(canvas, &font_small, canvas->width / 2, 380, COLOUR_MUTED,
			  "Enter: next page    Left: back    Esc: skip");
}

void draw_title_screen(const struct game *game)
{
	static const char *const choices[TITLE_CHOICES] = { "New game", "How to play", "Back to the boot menu" };
	const struct canvas *canvas = &game->canvas;

	for (int row = 0; row < canvas->height; row++)
		tint_rect(canvas, 0, row, canvas->width, 1, COLOUR_BACKGROUND,
			  (unsigned int)(row < 120 ? 200 : row < 200 ? 200 - (row - 120) * 3 / 2 : 80));
	draw_title(canvas, &font_title, canvas->width / 2, 104, 0x9ff3ff, 0x6a8cff, 0, "LAN LOUNGE");
	draw_text_centred(canvas, &font_body, canvas->width / 2, 136, COLOUR_TEXT,
			  "Run a cyber cafe, from a back room to the Grand hall.");
	for (int i = 0; i < TITLE_CHOICES; i++) {
		int y = 196 + i * 40;
		bool chosen = game->choice == i;

		fill_rounded(canvas, canvas->width / 2 - 120, y, 240, 34, 12, chosen ? COLOUR_ACCENT : COLOUR_PANEL,
			     chosen ? OPAQUE : 230);
		draw_text_centred(canvas, &font_body, canvas->width / 2, y + 23,
				  chosen ? COLOUR_BACKGROUND : COLOUR_TEXT, choices[i]);
	}
	draw_text_centred(canvas, &font_small, canvas->width / 2, canvas->height - 16, COLOUR_MUTED,
			  "Up and Down choose, Enter confirms");
}

void draw_end_screen(const struct game *game)
{
	const struct canvas *canvas = &game->canvas;
	const struct cafe *cafe = &game->cafe;
	struct text line;
	const char *heading = cafe->outcome == OUTCOME_WON ? "You made it!"
			      : cafe->outcome == OUTCOME_BANKRUPT ? "The bank closed the cafe"
								  : "Time is up";
	const char *about = cafe->outcome == OUTCOME_WON
		? "LAN Lounge fills the Grand hall and the bank account is healthy. The town has its favourite cafe."
		: cafe->outcome == OUTCOME_BANKRUPT
		? "The debts grew past what the bank allows. Keep an eye on the nightly bills, and grow a little slower."
		: "Day 60 has come and gone before LAN Lounge reached its goal. Busier machines and fair prices help.";

	tint_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_BACKGROUND, 200);
	draw_title(canvas, &font_big, canvas->width / 2, 100,
		   cafe->outcome == OUTCOME_WON ? 0xffe08a : COLOUR_TEXT,
		   cafe->outcome == OUTCOME_WON ? COLOUR_ACCENT : COLOUR_MUTED, 0, heading);
	draw_paragraph(canvas, &font_body, 130, 140, canvas->width - 260, 22, COLOUR_TEXT, about);
	text_clear(&line);
	text_add(&line, "Day ");
	text_add_int(&line, cafe->day);
	text_add(&line, "   ");
	text_add_cents(&line, cafe->cash_cents);
	text_add(&line, " in the bank   ");
	text_add_int(&line, cafe->total_served);
	text_add(&line, " customers served");
	draw_text_centred(canvas, &font_body, canvas->width / 2, 250, COLOUR_ACCENT, line.chars);
	draw_text_centred(canvas, &font_small, canvas->width / 2, 330, COLOUR_MUTED, "Press Enter for the title screen");
}
