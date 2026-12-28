/* The cafe's floor, drawn tile by tile from the back to the front. */

#include "view.h"

#include "text.h"

#define TILE_WIDTH 44
#define TILE_HEIGHT 22
#define ITEM_HEIGHT 72
#define WALL_HEIGHT 58
#define QUEUE_SHOWN 8
#define DECORATION_EVERY 3

extern const struct packed_sprite floor_0_a, floor_0_b, floor_1_a, floor_1_b, floor_2_a, floor_2_b;
extern const struct packed_sprite wall_0_u, wall_0_u_deco, wall_0_v, wall_0_v_deco, wall_1_u,
	wall_1_u_deco, wall_1_v, wall_1_v_deco, wall_2_u, wall_2_u_deco, wall_2_v, wall_2_v_deco;
extern const struct packed_sprite entrance, desk_office_idle, desk_office_busy, desk_gaming_idle,
	desk_gaming_busy, desk_pro_idle, desk_pro_busy, snack_bar, air_conditioner, plant, sofa;
extern const struct packed_sprite person_0, person_1, person_2, person_3, person_4, person_5;
extern const struct packed_sprite standing_0, standing_1, standing_2, standing_3, standing_4,
	standing_5, technician, broken, spanner, cursor;

void art_load(struct art *art)
{
	static const struct packed_sprite *const floors[VENUES][2] = {
		{ &floor_0_a, &floor_0_b }, { &floor_1_a, &floor_1_b }, { &floor_2_a, &floor_2_b },
	};
	static const struct packed_sprite *const walls[VENUES][2][2] = {
		{ { &wall_0_u, &wall_0_u_deco }, { &wall_0_v, &wall_0_v_deco } },
		{ { &wall_1_u, &wall_1_u_deco }, { &wall_1_v, &wall_1_v_deco } },
		{ { &wall_2_u, &wall_2_u_deco }, { &wall_2_v, &wall_2_v_deco } },
	};
	static const struct packed_sprite *const desks[TIERS][2] = {
		{ &desk_office_idle, &desk_office_busy },
		{ &desk_gaming_idle, &desk_gaming_busy },
		{ &desk_pro_idle, &desk_pro_busy },
	};
	static const struct packed_sprite *const people[6] = { &person_0, &person_1, &person_2,
							       &person_3, &person_4, &person_5 };
	static const struct packed_sprite *const standing[6] = { &standing_0, &standing_1, &standing_2,
								 &standing_3, &standing_4, &standing_5 };

	for (int venue = 0; venue < VENUES; venue++) {
		for (int i = 0; i < 2; i++) {
			unpack_sprite(&art->floors[venue][i], floors[venue][i]);
			unpack_sprite(&art->walls[venue][i][0], walls[venue][i][0]);
			unpack_sprite(&art->walls[venue][i][1], walls[venue][i][1]);
		}
	}
	for (int tier = 0; tier < TIERS; tier++) {
		unpack_sprite(&art->desks[tier][0], desks[tier][0]);
		unpack_sprite(&art->desks[tier][1], desks[tier][1]);
	}
	for (int look = 0; look < 6; look++) {
		unpack_sprite(&art->people[look], people[look]);
		unpack_sprite(&art->standing[look], standing[look]);
	}
	unpack_sprite(&art->entrance, &entrance);
	unpack_sprite(&art->snack_bar, &snack_bar);
	unpack_sprite(&art->air_conditioner, &air_conditioner);
	unpack_sprite(&art->plant, &plant);
	unpack_sprite(&art->sofa, &sofa);
	unpack_sprite(&art->technician, &technician);
	unpack_sprite(&art->broken, &broken);
	unpack_sprite(&art->spanner, &spanner);
	unpack_sprite(&art->cursor, &cursor);
}

void text_add_cents(struct text *text, int64_t cents)
{
	text_add_money(text, cents / 100);
}

/* Where tile (0, 0)'s top corner goes, so that the floor and its walls sit in the middle of the
 * floor area. */
struct origin {
	int x;
	int y;
};

static struct origin find_origin(const struct cafe *cafe, int centre_x)
{
	int width = cafe_width(cafe);
	int depth = cafe_depth(cafe);
	int centre_y = TOP_BAR_HEIGHT + (SCREEN_HEIGHT - TOP_BAR_HEIGHT - BOTTOM_BAR_HEIGHT) / 2;
	struct origin origin = {
		centre_x - (width - depth) * TILE_WIDTH / 4,
		centre_y + WALL_HEIGHT - ((width + depth) * TILE_HEIGHT / 2 + WALL_HEIGHT) / 2,
	};

	return origin;
}

/* Screen position of a point on the floor, with u and v in 1/16 tiles. */
static void floor_point(const struct origin *origin, int u, int v, int *x, int *y)
{
	*x = origin->x + (u - v) * TILE_WIDTH / 32;
	*y = origin->y + (u + v) * TILE_HEIGHT / 32;
}

/* A tile-sized picture whose bottom corner is the bottom corner of tile (x, y). */
static void draw_on_tile(const struct canvas *canvas, const struct origin *origin,
			 const struct sprite *sprite, int x, int y)
{
	int left;
	int top;

	floor_point(origin, x * 16, y * 16, &left, &top);
	draw_sprite(canvas, sprite, left - TILE_WIDTH / 2, top + TILE_HEIGHT - sprite->height, OPAQUE);
}

/* A standing figure with its feet at a point given in 1/16 tiles. */
static void draw_standing(const struct canvas *canvas, const struct origin *origin,
			  const struct sprite *sprite, int u, int v)
{
	int x;
	int y;

	floor_point(origin, u, v, &x, &y);
	draw_sprite(canvas, sprite, x - sprite->width / 2, y - sprite->height + 2, OPAQUE);
}

static void draw_tiles(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		       const struct origin *origin)
{
	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			const struct sprite *tile = cafe_is_entrance(cafe, x, y)
				? &art->entrance : &art->floors[cafe->venue][(x + y) % 2];

			draw_on_tile(canvas, origin, tile, x, y);
		}
	}
}

static void draw_walls(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		       const struct origin *origin)
{
	for (int x = 0; x < cafe_width(cafe); x++)
		draw_on_tile(canvas, origin, &art->walls[cafe->venue][0][x % DECORATION_EVERY == 1], x, 0);
	for (int y = 0; y < cafe_depth(cafe); y++)
		draw_on_tile(canvas, origin, &art->walls[cafe->venue][1][y % DECORATION_EVERY == 2], 0, y);
}

static bool technician_at(const struct cafe *cafe, int x, int y)
{
	for (int i = 0; i < cafe->technicians; i++) {
		if (cafe->jobs[i].x == x && cafe->jobs[i].y == y)
			return true;
	}
	return false;
}

static void draw_progress(const struct canvas *canvas, const struct origin *origin, int x, int y,
			  int done, int total)
{
	int left;
	int top;

	floor_point(origin, x * 16 + 8, y * 16 + 8, &left, &top);
	fill_rounded(canvas, left - 13, top - 48, 26, 5, 2, COLOUR_PANEL, OPAQUE);
	fill_rounded(canvas, left - 12, top - 47, 24 * done / (total ? total : 1), 3, 1, COLOUR_ACCENT, OPAQUE);
}

static void draw_machine(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
			 const struct origin *origin, int x, int y)
{
	const struct machine *machine = &cafe->floor[y][x];
	enum tier tier = machine_tier(machine->item);
	bool busy = machine->state == MACHINE_BUSY;

	draw_on_tile(canvas, origin, &art->desks[tier][busy], x, y);
	if (busy)
		draw_on_tile(canvas, origin, &art->people[cafe->customers[machine->customer].look], x, y);
	if (machine->state == MACHINE_BROKEN)
		draw_on_tile(canvas, origin, &art->broken, x, y);
	if (machine->state == MACHINE_SERVICING) {
		int left;
		int top;

		if (technician_at(cafe, x, y)) {
			draw_standing(canvas, origin, &art->technician, x * 16 + 14, y * 16 + 12);
		} else {
			floor_point(origin, x * 16 + 8, y * 16 + 8, &left, &top);
			draw_sprite(canvas, &art->spanner, left - 8, top - 40, OPAQUE);
		}
		draw_progress(canvas, origin, x, y, machine->work_total - machine->work_left, machine->work_total);
	}
}

static void draw_items(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		       const struct origin *origin)
{
	/* Back to front: along each diagonal of the floor in turn. */
	for (int diagonal = 0; diagonal < cafe_width(cafe) + cafe_depth(cafe) - 1; diagonal++) {
		for (int x = 0; x <= diagonal; x++) {
			int y = diagonal - x;
			const struct machine *machine;

			if (x >= cafe_width(cafe) || y >= cafe_depth(cafe))
				continue;
			machine = &cafe->floor[y][x];
			if (is_machine(machine->item))
				draw_machine(canvas, art, cafe, origin, x, y);
			else if (machine->item == ITEM_SNACK_BAR)
				draw_on_tile(canvas, origin, &art->snack_bar, x, y);
			else if (machine->item == ITEM_AIR_CONDITIONER)
				draw_on_tile(canvas, origin, &art->air_conditioner, x, y);
			else if (machine->item == ITEM_PLANT)
				draw_on_tile(canvas, origin, &art->plant, x, y);
			else if (machine->item == ITEM_SOFA)
				draw_on_tile(canvas, origin, &art->sofa, x, y);
		}
	}
}

/* People waiting stand in line along the open front edge, starting at the entrance. */
static void draw_queue(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		       const struct origin *origin)
{
	int shown = 0;
	int waiting = cafe_count_waiting(cafe);
	int depth = cafe_depth(cafe) * 16;

	for (int i = 0; i < MAX_CUSTOMERS && shown < QUEUE_SHOWN; i++) {
		const struct customer *customer = &cafe->customers[i];

		if (customer->state != CUSTOMER_WAITING)
			continue;
		draw_standing(canvas, origin, &art->standing[customer->look], 6 + shown * 10, depth + 6);
		shown++;
	}
	if (waiting > QUEUE_SHOWN) {
		struct text text;
		int x;
		int y;

		text_clear(&text);
		text_add_char(&text, '+');
		text_add_int(&text, waiting - QUEUE_SHOWN);
		floor_point(origin, 6 + shown * 10, depth + 6, &x, &y);
		draw_text(canvas, &font_small, x, y - 8, COLOUR_TEXT, text.chars);
	}
}

void draw_floor(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		int centre_x, int cursor_x, int cursor_y, uint32_t frame)
{
	struct origin origin = find_origin(cafe, centre_x);

	draw_tiles(canvas, art, cafe, &origin);
	draw_walls(canvas, art, cafe, &origin);
	if (cursor_x >= 0)
		draw_on_tile(canvas, &origin, &art->cursor, cursor_x, cursor_y);
	draw_items(canvas, art, cafe, &origin);
	draw_queue(canvas, art, cafe, &origin);
	if (cursor_x >= 0 && (frame / 20) % 2 == 0 && cafe->floor[cursor_y][cursor_x].item != ITEM_NONE) {
		int x;
		int y;

		floor_point(&origin, cursor_x * 16 + 8, cursor_y * 16 + 8, &x, &y);
		fill_circle(canvas, x, y - 58, 3, COLOUR_ACCENT, OPAQUE);
	}
}
