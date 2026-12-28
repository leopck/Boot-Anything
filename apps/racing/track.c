#include "track.h"

#include "platform.h"
#include "random.h"

/* Piece lengths in segments, curves in whole steps (CURVE_ONE) and hills in segment lengths. */
enum { SHORT = 25, MEDIUM = 50, LONG = 100 };
enum { EASY = 2, BEND = 4, HARD = 6 };
enum { LOW = 20, MID = 40, HIGH = 60 };

/* A stretch of road: it eases into its curve over `enter` segments, keeps it for `hold` and eases
 * out over `leave`, while climbing or falling by `hill` over the whole length. */
struct piece {
	uint16_t enter;
	uint16_t hold;
	uint16_t leave;
	int8_t curve;
	int8_t hill;
};

#define END { 0, 0, 0, 0, 0 }

static const struct piece harbour_pieces[] = {
	{ SHORT, SHORT, SHORT, 0, 0 },
	{ MEDIUM, MEDIUM, MEDIUM, -EASY, 0 },
	{ SHORT, MEDIUM, SHORT, 0, LOW },
	{ MEDIUM, LONG, MEDIUM, 3, 0 },
	{ SHORT, SHORT, SHORT, 0, -LOW },
	{ MEDIUM, MEDIUM, MEDIUM, -BEND, LOW },
	{ MEDIUM, MEDIUM, MEDIUM, 0, 0 },
	{ SHORT, MEDIUM, SHORT, 5, -LOW },
	{ MEDIUM, MEDIUM, MEDIUM, -3, 0 },
	{ SHORT, LONG, SHORT, 0, MID },
	{ MEDIUM, MEDIUM, MEDIUM, BEND, -MID },
	{ SHORT, SHORT, SHORT, -HARD, 0 },
	{ MEDIUM, LONG, MEDIUM, EASY, 0 },
	{ MEDIUM, MEDIUM, MEDIUM, 0, -LOW },
	{ SHORT, MEDIUM, SHORT, -BEND, LOW },
	END,
};

static const struct piece canyon_pieces[] = {
	{ SHORT, SHORT, SHORT, 0, 0 },
	{ SHORT, MEDIUM, SHORT, 0, MID },
	{ MEDIUM, MEDIUM, MEDIUM, BEND, -LOW },
	{ SHORT, SHORT, SHORT, 0, HIGH },
	{ SHORT, SHORT, SHORT, 0, -HIGH },
	{ MEDIUM, MEDIUM, MEDIUM, -5, LOW },
	{ SHORT, SHORT, SHORT, 0, -LOW },
	{ SHORT, SHORT, SHORT, 0, LOW },
	{ SHORT, SHORT, SHORT, 0, -LOW },
	{ MEDIUM, LONG, MEDIUM, 3, MID },
	{ SHORT, MEDIUM, SHORT, -HARD, 0 },
	{ MEDIUM, MEDIUM, MEDIUM, 0, -HIGH },
	{ SHORT, MEDIUM, SHORT, HARD, LOW },
	{ MEDIUM, MEDIUM, MEDIUM, -EASY, 0 },
	{ SHORT, LONG, SHORT, 0, -LOW },
	END,
};

static const struct piece neon_pieces[] = {
	{ SHORT, SHORT, SHORT, 0, 0 },
	{ SHORT, SHORT, SHORT, BEND, 0 },
	{ SHORT, SHORT, SHORT, -BEND, 0 },
	{ MEDIUM, MEDIUM, MEDIUM, 0, LOW },
	{ SHORT, MEDIUM, SHORT, HARD, 0 },
	{ SHORT, SHORT, SHORT, 0, -LOW },
	{ SHORT, MEDIUM, SHORT, -HARD, 0 },
	{ MEDIUM, LONG, MEDIUM, 0, 0 },
	{ SHORT, SHORT, SHORT, 5, LOW },
	{ SHORT, SHORT, SHORT, -5, 0 },
	{ SHORT, SHORT, SHORT, 5, -LOW },
	{ MEDIUM, MEDIUM, MEDIUM, -EASY, 0 },
	{ SHORT, MEDIUM, SHORT, -HARD, 0 },
	{ MEDIUM, MEDIUM, MEDIUM, 3, MID },
	{ MEDIUM, MEDIUM, MEDIUM, 0, -MID },
	{ SHORT, SHORT, SHORT, BEND, 0 },
	END,
};

/* A straight that brings the road back to the height where the loop started. */
#define HOMECOMING_LENGTH 100

const struct prop_shape prop_shapes[PROP_COUNT] = {
	[PROP_PALM] = { 2800, 180 },
	[PROP_TREE] = { 2300, 260 },
	[PROP_BUSH] = { 700, 0 },
	[PROP_HOUSE] = { 1900, 1300 },
	[PROP_CACTUS] = { 1500, 160 },
	[PROP_ROCK] = { 1000, 700 },
	[PROP_MESA_SIGN] = { 1400, 120 },
	[PROP_LAMP] = { 2600, 90 },
	[PROP_TOWER] = { 7000, 1800 },
	[PROP_NEON_SIGN] = { 2100, 150 },
	[PROP_BILLBOARD] = { 1900, 150 },
	[PROP_CHEVRON_LEFT] = { 750, 120 },
	[PROP_CHEVRON_RIGHT] = { 750, 120 },
	[PROP_START_ARCH] = { 3000, 0 },
};

/* Fixed-point helpers, with p from 0 to 65536. */
#define WHOLE 65536

static int32_t ease_in(int32_t from, int32_t to, int64_t p)
{
	return from + (int32_t)((to - from) * (p * p / WHOLE) / WHOLE);
}

static int32_t ease_out(int32_t from, int32_t to, int64_t p)
{
	int64_t rest = WHOLE - p;

	return from + (int32_t)((to - from) * (WHOLE - rest * rest / WHOLE) / WHOLE);
}

static int32_t ease_in_out(int32_t from, int32_t to, int64_t p)
{
	int64_t smooth = p * p / WHOLE * (3 * WHOLE - 2 * p) / WHOLE;

	return from + (int32_t)((to - from) * smooth / WHOLE);
}

static int piece_length(const struct piece *piece)
{
	return piece->enter + piece->hold + piece->leave;
}

static int pieces_length(const struct piece *pieces)
{
	int count = 0;

	for (; piece_length(pieces); pieces++)
		count += piece_length(pieces);
	return count + HOMECOMING_LENGTH;
}

/* Lays out one piece from segment `first`, starting at height `y`. Returns the height at its end. */
static int32_t lay_piece(struct segment *segments, int first, const struct piece *piece, int32_t y)
{
	int total = piece_length(piece);
	int32_t curve = piece->curve * CURVE_ONE;
	int32_t end_y = y + piece->hill * SEGMENT_LENGTH;

	for (int i = 0; i < total; i++) {
		struct segment *segment = &segments[first + i];

		if (i < piece->enter)
			segment->curve = (int16_t)ease_in(0, curve, (int64_t)i * WHOLE / piece->enter);
		else if (i < piece->enter + piece->hold)
			segment->curve = (int16_t)curve;
		else
			segment->curve = (int16_t)ease_out(curve, 0,
				(int64_t)(i - piece->enter - piece->hold) * WHOLE / piece->leave);
		segment->y = ease_in_out(y, end_y, (int64_t)i * WHOLE / total);
	}
	return end_y;
}

static void lay_road(struct track *track, const struct piece *pieces)
{
	int first = 0;
	int32_t y = 0;

	for (; piece_length(pieces); pieces++) {
		y = lay_piece(track->segments, first, pieces, y);
		first += piece_length(pieces);
	}
	{
		struct piece homecoming = { 0, HOMECOMING_LENGTH, 0, 0, (int8_t)(-y / SEGMENT_LENGTH) };

		lay_piece(track->segments, first, &homecoming, y);
	}
}

static void place(struct segment *segment, enum prop prop, int32_t offset)
{
	for (int i = 0; i < MAX_ROADSIDE; i++) {
		if (segment->roadside[i].prop == PROP_NONE) {
			segment->roadside[i].prop = (uint8_t)prop;
			segment->roadside[i].offset = offset;
			return;
		}
	}
}

/* A sideways position between `low` and `high` road half-widths (in tenths), on one side. */
static int32_t beside(struct random *random, int low_tenths, int high_tenths, int side)
{
	return side * random_between(random, low_tenths, high_tenths) * ROAD_EDGE / 10;
}

static int random_side(struct random *random)
{
	return random_below(random, 2) ? 1 : -1;
}

/* Arrows on the outside of sharp curves, which warn and are something to crash into. */
static void place_chevrons(struct segment *segment, int index)
{
	if (index % 5 || (segment->curve > -BEND * CURVE_ONE && segment->curve < BEND * CURVE_ONE))
		return;
	if (segment->curve > 0)
		place(segment, PROP_CHEVRON_RIGHT, -ROAD_EDGE * 13 / 10);
	else
		place(segment, PROP_CHEVRON_LEFT, ROAD_EDGE * 13 / 10);
}

static void dress_harbour(struct segment *segment, int index, struct random *random)
{
	if (index % 6 == 0)
		place(segment, PROP_PALM, beside(random, 14, 17, index % 12 ? 1 : -1));
	if (index % 53 == 20)
		place(segment, PROP_BILLBOARD, beside(random, 16, 18, random_side(random)));
	else if (index % 9 == 4 && random_below(random, 3) == 0)
		place(segment, PROP_HOUSE, beside(random, 24, 34, random_side(random)));
	else if (index % 3 == 1)
		place(segment, random_below(random, 3) ? PROP_BUSH : PROP_TREE,
		      beside(random, 13, 30, random_side(random)));
}

static void dress_canyon(struct segment *segment, int index, struct random *random)
{
	if (index % 7 == 0)
		place(segment, PROP_CACTUS, beside(random, 14, 26, random_side(random)));
	if (index % 61 == 30)
		place(segment, PROP_MESA_SIGN, beside(random, 15, 17, random_side(random)));
	else if (index % 4 == 2 && random_below(random, 2) == 0)
		place(segment, PROP_ROCK, beside(random, 15, 40, random_side(random)));
}

static void dress_neon(struct segment *segment, int index, struct random *random)
{
	if (index % 10 == 0) {
		place(segment, PROP_LAMP, -ROAD_EDGE * 12 / 10);
		place(segment, PROP_LAMP, ROAD_EDGE * 12 / 10);
		return;
	}
	if (index % 47 == 23)
		place(segment, PROP_NEON_SIGN, beside(random, 15, 17, random_side(random)));
	else if (index % 5 == 3)
		place(segment, PROP_TOWER, beside(random, 26, 40, random_side(random)));
}

static void dress(struct track *track, uint32_t seed)
{
	struct random random;

	random_seed(&random, seed);
	place(&track->segments[2], PROP_START_ARCH, 0);
	for (int i = 8; i < track->count - 4; i++) {
		struct segment *segment = &track->segments[i];

		place_chevrons(segment, i);
		if (track->mood == MOOD_DAY)
			dress_harbour(segment, i, &random);
		else if (track->mood == MOOD_DUSK)
			dress_canyon(segment, i, &random);
		else
			dress_neon(segment, i, &random);
	}
}

static void build(struct track *track, const char *name, const char *place_name, enum mood mood,
		  const struct piece *pieces, uint32_t seed)
{
	track->name = name;
	track->place = place_name;
	track->mood = mood;
	track->count = pieces_length(pieces);
	track->length = track->count * SEGMENT_LENGTH;
	track->segments = platform_allocate((size_t)track->count * sizeof(*track->segments));
	lay_road(track, pieces);
	dress(track, seed);
}

void tracks_build(struct track tracks[TRACK_COUNT])
{
	build(&tracks[0], "Harbour Run", "Seaside, at noon", MOOD_DAY, harbour_pieces, 11);
	build(&tracks[1], "Red Canyon", "Desert, at sundown", MOOD_DUSK, canyon_pieces, 22);
	build(&tracks[2], "Neon Loop", "City, at midnight", MOOD_NIGHT, neon_pieces, 33);
}

static int64_t wrap(const struct track *track, int64_t z)
{
	z %= track->length;
	return z < 0 ? z + track->length : z;
}

const struct segment *track_segment(const struct track *track, int64_t z)
{
	return &track->segments[wrap(track, z) / SEGMENT_LENGTH];
}

int32_t track_height(const struct track *track, int64_t z)
{
	int64_t along = wrap(track, z);
	int index = (int)(along / SEGMENT_LENGTH);
	int32_t from = track->segments[index].y;
	int32_t to = track->segments[(index + 1) % track->count].y;

	return from + (int32_t)((to - from) * (along % SEGMENT_LENGTH) / SEGMENT_LENGTH);
}
