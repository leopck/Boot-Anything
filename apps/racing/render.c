#include "render.h"

#include "random.h"

/* The camera: 1/tan(half the field of view) in 1/65536, its height above the road, and how far
 * ahead of it the player's car is, so that the car stands near the bottom of the screen. */
#define DEPTH 54984
#define HALF_WIDTH (SCREEN_WIDTH / 2)
#define CAMERA_HEIGHT 1000
#define CAR_ROW (SCREEN_HEIGHT - 10)
#define PLAYER_Z ((int64_t)CAMERA_HEIGHT * DEPTH * HALF_WIDTH / (65536 * (CAR_ROW - HORIZON)))
#define DRAW_DISTANCE 200
#define NEAR_PLANE 40
/* Segments beyond this share of the draw distance fade into the haze. */
#define FOG_START 30
/* How fast each backdrop slides, in 1/256 pixels per world unit per curve step. */
#define SKY_SLIDE 1
#define FAR_SLIDE 3
#define NEAR_SLIDE 6

struct palette {
	uint32_t fog;
	uint32_t grass[2];
	uint32_t road[2];
	uint32_t kerb[2];
	uint32_t line;
	bool lights; /* dark enough for headlights and glowing tail lights */
};

static const struct palette palettes[] = {
	[MOOD_DAY] = { 0xb4e0ff, { 0x62b04e, 0x58a346 }, { 0x6e7073, 0x696b6e },
		       { 0xe8e4dc, 0xc8443a }, 0xf4f2ec, false },
	[MOOD_DUSK] = { 0xf29a62, { 0xd99a5e, 0xcf8f54 }, { 0x5e4c55, 0x58474f },
			{ 0xfff0dc, 0xf2a65a }, 0xffe6c4, false },
	[MOOD_NIGHT] = { 0x2a2050, { 0x1d2734, 0x19222e }, { 0x2c2f3a, 0x292c36 },
			 { 0x3fd0e8, 0xe04fd0 }, 0xf2e6a0, true },
};

/* A point of the road's middle line on the screen. */
struct point {
	int32_t x;      /* 1/256 pixels */
	int32_t y;      /* 1/256 pixels */
	int64_t scale;  /* pixels per world unit, in 1/2^32 */
};

/* One segment as seen this frame. */
struct seen {
	struct point near;
	struct point far;
	int clip;     /* rows from here down belong to nearer road */
	bool visible;
};

extern const struct packed_sprite prop_palm, prop_tree, prop_bush, prop_house, prop_cactus,
	prop_rock, prop_mesa_sign, prop_lamp, prop_tower, prop_neon_sign, prop_billboard,
	prop_chevron_left, prop_chevron_right, prop_start_arch;
extern const struct packed_sprite car_player_left, car_player_straight, car_player_right, car_teal,
	car_violet, car_yellow;

void art_load(struct art *art)
{
	static const struct packed_sprite *const props[PROP_COUNT] = {
		[PROP_PALM] = &prop_palm, [PROP_TREE] = &prop_tree, [PROP_BUSH] = &prop_bush,
		[PROP_HOUSE] = &prop_house, [PROP_CACTUS] = &prop_cactus, [PROP_ROCK] = &prop_rock,
		[PROP_MESA_SIGN] = &prop_mesa_sign, [PROP_LAMP] = &prop_lamp,
		[PROP_TOWER] = &prop_tower, [PROP_NEON_SIGN] = &prop_neon_sign,
		[PROP_BILLBOARD] = &prop_billboard, [PROP_CHEVRON_LEFT] = &prop_chevron_left,
		[PROP_CHEVRON_RIGHT] = &prop_chevron_right, [PROP_START_ARCH] = &prop_start_arch,
	};
	static const struct packed_sprite *const player[3] = { &car_player_left, &car_player_straight,
							       &car_player_right };
	static const struct packed_sprite *const rivals[RACERS - 1] = { &car_teal, &car_violet,
									&car_yellow };

	for (int i = 1; i < PROP_COUNT; i++)
		unpack_sprite(&art->props[i], props[i]);
	for (int i = 0; i < 3; i++)
		unpack_sprite(&art->player[i], player[i]);
	for (int i = 0; i < RACERS - 1; i++)
		unpack_sprite(&art->rivals[i], rivals[i]);
	for (int mood = MOOD_DAY; mood <= MOOD_NIGHT; mood++)
		backdrop_build(&art->backdrops[mood], (enum mood)mood);
}

static int64_t player_z(const struct race *race)
{
	return race->cars[PLAYER].distance / DISTANCE_ONE;
}

static int32_t world_x(int32_t x)
{
	return (int32_t)((int64_t)x * ROAD_HALF_WIDTH / ROAD_EDGE);
}

void view_reset(struct view *view, const struct race *race)
{
	view->sky_offset = 0;
	view->far_offset = 0;
	view->near_offset = 0;
	view->last_distance = player_z(race);
}

void view_follow(struct view *view, const struct race *race)
{
	int64_t z = player_z(race);
	int32_t travelled = (int32_t)(z - view->last_distance);
	int32_t curve = track_segment(race->track, z)->curve;

	view->sky_offset += curve * travelled * SKY_SLIDE / CURVE_ONE;
	view->far_offset += curve * travelled * FAR_SLIDE / CURVE_ONE;
	view->near_offset += curve * travelled * NEAR_SLIDE / CURVE_ONE;
	view->last_distance = z;
}

/* The segment the camera is in, as an index into the track, and how far into it it is. */
static int camera_segment(const struct race *race, int64_t *into)
{
	int64_t camera_z = player_z(race) - PLAYER_Z;
	int64_t length = race->track->length;
	int64_t wrapped = (camera_z % length + length) % length;

	*into = wrapped % SEGMENT_LENGTH;
	return (int)(wrapped / SEGMENT_LENGTH);
}

static struct point project(int64_t dx, int64_t dy, int64_t dz)
{
	struct point point;

	dz = dz < NEAR_PLANE ? NEAR_PLANE : dz;
	point.scale = ((int64_t)DEPTH * HALF_WIDTH << 16) / dz;
	point.x = HALF_WIDTH * 256 + (int32_t)((dx * point.scale) >> 24);
	point.y = HORIZON * 256 - (int32_t)((dy * point.scale) >> 24);
	return point;
}

/* World units at a point's distance, in 1/256 pixels. */
static int32_t screen_size(const struct point *point, int64_t world)
{
	return (int32_t)((world * point->scale) >> 24);
}

static unsigned int fog_at(int n)
{
	int start = DRAW_DISTANCE * FOG_START / 100;
	int64_t beyond = n - start;

	if (beyond <= 0)
		return 0;
	return (unsigned int)(beyond * beyond * 235 / ((int64_t)(DRAW_DISTANCE - start) * (DRAW_DISTANCE - start)));
}

/* The colours of one segment's rows. */
struct segment_colours {
	uint32_t grass;
	uint32_t road;
	uint32_t kerb;
	uint32_t line;
	bool lanes;
	bool chequered;
};

static struct segment_colours colours_for(const struct palette *palette, int index, int n)
{
	int band = (index / RUMBLE_LENGTH) % 2;
	unsigned int fog = fog_at(n);
	struct segment_colours colours = {
		blend(palette->grass[band], palette->fog, fog), blend(palette->road[band], palette->fog, fog),
		blend(palette->kerb[band], palette->fog, fog), blend(palette->line, palette->fog, fog),
		band == 0, index < 2,
	};

	return colours;
}

static void draw_chequered_row(const struct canvas *canvas, int row, int32_t centre, int32_t half,
			       bool odd)
{
	int32_t square = half / 8;

	if (square < 256)
		return;
	for (int i = 0; i < 16; i++) {
		int32_t left = centre - half + i * square;

		fill_span(canvas, row, left, left + square, (i + odd) % 2 ? 0xf4f2ec : 0x1a1a1a);
	}
}

static void draw_road_row(const struct canvas *canvas, int row, int32_t centre, int32_t half,
			  const struct segment_colours *colours, bool odd_square, bool edge_lines)
{
	int32_t kerb = half / 7;
	int32_t line = half / 40 > 64 ? half / 40 : 64;

	fill_rect(canvas, 0, row, canvas->width, 1, colours->grass);
	fill_span(canvas, row, centre - half - kerb, centre + half + kerb, colours->kerb);
	fill_span(canvas, row, centre - half, centre + half, colours->road);
	if (colours->chequered) {
		draw_chequered_row(canvas, row, centre, half, odd_square);
		return;
	}
	if (edge_lines) {
		fill_span(canvas, row, centre - half + line, centre - half + 3 * line, colours->line);
		fill_span(canvas, row, centre + half - 3 * line, centre + half - line, colours->line);
	}
	if (!colours->lanes)
		return;
	for (int lane = 1; lane < LANES; lane++) {
		int32_t x = centre - half + 2 * half * lane / LANES;

		fill_span(canvas, row, x - line, x + line, colours->line);
	}
}

/* The rows of one segment that nearer road has not covered yet. */
static void draw_segment(const struct canvas *canvas, const struct seen *seen,
			 const struct segment_colours *colours, int max_row, bool edge_lines)
{
	int32_t top = seen->far.y;
	int32_t bottom = seen->near.y;
	int32_t far_half = screen_size(&seen->far, ROAD_HALF_WIDTH);
	int32_t near_half = screen_size(&seen->near, ROAD_HALF_WIDTH);
	int first = top >> 8 > 0 ? top >> 8 : 0;
	int last = bottom >> 8 < max_row ? bottom >> 8 : max_row;

	for (int row = first; row < last; row++) {
		int64_t along = ((int64_t)row * 256 + 128 - top) * 65536 / (bottom - top);
		int32_t centre = seen->far.x + (int32_t)((seen->near.x - seen->far.x) * along / 65536);
		int32_t half = far_half + (int32_t)((near_half - far_half) * along / 65536);

		draw_road_row(canvas, row, centre, half, colours, along > 32768, edge_lines);
	}
}

/* Projects and draws the road from near to far. Returns the highest row the road reaches. */
static int draw_road(const struct canvas *canvas, const struct race *race, struct seen *seen)
{
	const struct track *track = race->track;
	const struct palette *palette = &palettes[track->mood];
	int64_t into;
	int first = camera_segment(race, &into);
	int64_t camera_x = world_x(race->cars[PLAYER].x);
	int64_t camera_y = track_height(track, player_z(race)) + CAMERA_HEIGHT;
	int64_t x = 0; /* the middle of the road, in 1/CURVE_ONE world units */
	int64_t dx = -(int64_t)track->segments[first].curve * into / SEGMENT_LENGTH;
	int max_row = canvas->height;

	for (int n = 0; n < DRAW_DISTANCE; n++) {
		int index = (first + n) % track->count;
		const struct segment *segment = &track->segments[index];
		const struct segment *next = &track->segments[(index + 1) % track->count];
		int64_t near_z = n * SEGMENT_LENGTH - into;
		struct segment_colours colours = colours_for(palette, index, n);

		seen[n].near = project(x / CURVE_ONE - camera_x, segment->y - camera_y, near_z);
		seen[n].far = project((x + dx) / CURVE_ONE - camera_x, next->y - camera_y,
				      near_z + SEGMENT_LENGTH);
		seen[n].clip = max_row;
		x += dx;
		dx += segment->curve;
		seen[n].visible = near_z + SEGMENT_LENGTH > NEAR_PLANE;
		if (!seen[n].visible || seen[n].far.y >= seen[n].near.y || seen[n].far.y >> 8 >= max_row)
			continue;
		draw_segment(canvas, &seen[n], &colours, max_row, palette->lights);
		max_row = seen[n].far.y >> 8 > 0 ? seen[n].far.y >> 8 : 0;
	}
	return max_row;
}

static void draw_backdrop(const struct canvas *canvas, const struct backdrop *backdrop,
			  const struct view *view, uint32_t ground, int max_row)
{
	draw_sprite_wrapped(canvas, &backdrop->sky, view->sky_offset / 256, 0, max_row);
	draw_sprite_wrapped(canvas, &backdrop->far, view->far_offset / 256,
			    HORIZON + FAR_SINK - FAR_HEIGHT, max_row);
	draw_sprite_wrapped(canvas, &backdrop->near, view->near_offset / 256,
			    HORIZON + NEAR_SINK - NEAR_HEIGHT, max_row);
	fill_rect(canvas, 0, HORIZON + NEAR_SINK, canvas->width, max_row - HORIZON - NEAR_SINK, ground);
}

static void draw_glow(const struct canvas *canvas, int x, int y, int radius, uint32_t colour)
{
	if (radius < 2)
		return;
	fill_circle(canvas, x, y, radius * 2, colour, 40);
	fill_circle(canvas, x, y, radius, colour, 110);
}

/* A car's picture with its bottom middle at (x, y), `width` wide. */
static void draw_car(const struct canvas *canvas, const struct sprite *sprite, int x, int y,
		     int width, int clip, bool lit)
{
	int height = width * sprite->height / sprite->width;

	if (width < 2 || width > 4 * SCREEN_WIDTH)
		return;
	draw_sprite_scaled(canvas, sprite, x - width / 2, y - height, width, height, clip);
	if (!lit)
		return;
	draw_glow(canvas, x - width * 29 / 100, y - height * 50 / 100, width / 14, 0xff3a2a);
	draw_glow(canvas, x + width * 29 / 100, y - height * 50 / 100, width / 14, 0xff3a2a);
}

static void draw_roadside(const struct canvas *canvas, const struct art *art, const struct seen *seen,
			  const struct segment *segment)
{
	for (int i = 0; i < MAX_ROADSIDE; i++) {
		const struct roadside *roadside = &segment->roadside[i];
		const struct sprite *sprite = &art->props[roadside->prop];
		int height;
		int width;
		int x;

		if (roadside->prop == PROP_NONE)
			continue;
		height = screen_size(&seen->near, prop_shapes[roadside->prop].height) >> 8;
		width = height * sprite->width / sprite->height;
		x = (seen->near.x + screen_size(&seen->near, world_x(roadside->offset))) >> 8;
		if (height < 1 || height > 3 * SCREEN_HEIGHT)
			continue;
		draw_sprite_scaled(canvas, sprite, x - width / 2, (seen->near.y >> 8) - height, width,
				   height, seen->clip);
	}
}

/* Where a car is in front of the camera: which seen segment, and how far along it. */
static bool place_car(const struct race *race, const struct car *car, int *n, int32_t *along)
{
	int64_t camera_z = player_z(race) - PLAYER_Z;
	int64_t length = race->track->length;
	int64_t ahead = ((car->distance / DISTANCE_ONE - camera_z) % length + length) % length;
	int64_t into;

	camera_segment(race, &into);
	if (ahead <= PLAYER_Z / 2 || ahead >= (int64_t)(DRAW_DISTANCE - 1) * SEGMENT_LENGTH)
		return false;
	*n = (int)((ahead + into) / SEGMENT_LENGTH);
	*along = (int32_t)((ahead + into) % SEGMENT_LENGTH * 256 / SEGMENT_LENGTH);
	return true;
}

static void draw_rival(const struct canvas *canvas, const struct art *art, const struct race *race,
		       const struct seen *seen, int index, bool lit)
{
	const struct car *car = &race->cars[index];
	struct point point;
	int32_t along;
	int n;

	if (!place_car(race, car, &n, &along) || !seen[n].visible)
		return;
	point.x = seen[n].near.x + (seen[n].far.x - seen[n].near.x) * along / 256;
	point.y = seen[n].near.y + (seen[n].far.y - seen[n].near.y) * along / 256;
	point.scale = seen[n].near.scale + (seen[n].far.scale - seen[n].near.scale) * along / 256;
	draw_car(canvas, &art->rivals[index - 1], (point.x + screen_size(&point, world_x(car->x))) >> 8,
		 point.y >> 8, screen_size(&point, 2 * CAR_HALF_WIDTH * 108 / 100) >> 8, seen[n].clip,
		 lit || car->braking);
}

/* Props and rivals from far to near, each hidden behind any hill in front of it. */
static void draw_sprites(const struct canvas *canvas, const struct art *art, const struct race *race,
			 const struct seen *seen, bool lit)
{
	const struct track *track = race->track;
	int64_t into;
	int first = camera_segment(race, &into);

	for (int n = DRAW_DISTANCE - 1; n >= 0; n--) {
		if (!seen[n].visible)
			continue;
		draw_roadside(canvas, art, &seen[n], &track->segments[(first + n) % track->count]);
		for (int i = 1; i < RACERS; i++) {
			int car_n;
			int32_t along;

			if (place_car(race, &race->cars[i], &car_n, &along) && car_n == n)
				draw_rival(canvas, art, race, seen, i, lit);
		}
	}
}

static void draw_headlights(const struct canvas *canvas)
{
	for (int row = HORIZON + 70; row < canvas->height; row++) {
		int depth = row - HORIZON - 70;
		int half = 40 + depth * 2;

		for (int band = 0; band < 3; band++)
			tint_rect(canvas, HALF_WIDTH - half * (3 - band) / 3, row, half * 2 * (3 - band) / 3,
				  1, 0xfff2c8, (unsigned int)(4 + depth / 10));
	}
}

static void draw_player(const struct canvas *canvas, const struct art *art, const struct race *race,
			bool lit)
{
	const struct car *car = &race->cars[PLAYER];
	struct point point = project(0, 0, PLAYER_Z);
	int width = screen_size(&point, 2 * CAR_HALF_WIDTH * 108 / 100) >> 8;
	int lean = car->steer < -STEER_FULL / 4 ? 0 : car->steer > STEER_FULL / 4 ? 2 : 1;
	int bounce = car->speed > MAX_SPEED / 3 && (race->ticks / 5) % 2 ? 1 : 0;
	int shake = 0;

	if (car->crash_ticks) {
		lean = (car->crash_ticks / 6) % 2 ? 0 : 2;
		shake = (car->crash_ticks / 3) % 2 ? 3 : -3;
	} else if (car->bump_ticks) {
		shake = (car->bump_ticks / 2) % 2 ? 2 : -2;
	}
	draw_car(canvas, &art->player[lean], HALF_WIDTH + shake, CAR_ROW + bounce, width,
		 canvas->height, lit || car->braking);
}

/* Streaks along the sides of the screen while a boost lasts. */
static void draw_boost(const struct canvas *canvas, const struct race *race)
{
	struct random random;
	int64_t frame = race->ticks / 3;

	random_seed(&random, (uint32_t)frame * 2654435761u + 1);
	for (int i = 0; i < 26; i++) {
		int row = random_between(&random, HORIZON + 10, canvas->height - 4);
		int length = random_between(&random, 30, 110);
		int side = random_below(&random, 2);
		int inset = random_between(&random, 0, 60);

		tint_rect(canvas, side ? canvas->width - inset - length : inset, row, length, 2, 0xfff4e0, 120);
	}
	tint_rect(canvas, 0, 0, canvas->width, canvas->height, COLOUR_ACCENT, 18);
}

void draw_world(const struct canvas *canvas, const struct art *art, const struct race *race,
		const struct view *view)
{
	static struct seen seen[DRAW_DISTANCE];
	const struct palette *palette = &palettes[race->track->mood];
	int horizon_row = draw_road(canvas, race, seen);

	draw_backdrop(canvas, &art->backdrops[race->track->mood], view,
		      blend(palette->grass[1], palette->fog, 120), horizon_row);
	if (palette->lights)
		draw_headlights(canvas);
	draw_sprites(canvas, art, race, seen, palette->lights);
	draw_player(canvas, art, race, palette->lights);
	if (race->cars[PLAYER].boost_ticks)
		draw_boost(canvas, race);
}
