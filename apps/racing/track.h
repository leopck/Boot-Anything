/* The three tracks: the road's curves and hills, and what stands beside it.
 *
 * A track is a loop of equally long segments. Distances are in world units; a segment is
 * SEGMENT_LENGTH long and the road is 2 * ROAD_HALF_WIDTH wide. Sideways positions are in
 * 1/4096 of the road's half-width (ROAD_EDGE): 0 is the middle, -ROAD_EDGE the left edge.
 */

#ifndef RACING_TRACK_H
#define RACING_TRACK_H

#include <stdint.h>

#define SEGMENT_LENGTH 200
#define ROAD_HALF_WIDTH 2000
#define ROAD_EDGE 4096
#define LANES 3
/* Segments per band of kerb colour. */
#define RUMBLE_LENGTH 3
#define MAX_ROADSIDE 2
#define CURVE_ONE 16

enum mood { MOOD_DAY, MOOD_DUSK, MOOD_NIGHT };

/* What can stand beside the road; art.py draws one sprite for each. */
enum prop {
	PROP_NONE,
	PROP_PALM,
	PROP_TREE,
	PROP_BUSH,
	PROP_HOUSE,
	PROP_CACTUS,
	PROP_ROCK,
	PROP_MESA_SIGN,
	PROP_LAMP,
	PROP_TOWER,
	PROP_NEON_SIGN,
	PROP_BILLBOARD,
	PROP_CHEVRON_LEFT,
	PROP_CHEVRON_RIGHT,
	PROP_START_ARCH,
	PROP_COUNT,
};

/* How a prop stands in the world. The picture's width follows from its height and its art. */
struct prop_shape {
	int32_t height;     /* world units */
	int32_t solid_half; /* half the width that a car crashes into, 0 for none */
};

extern const struct prop_shape prop_shapes[PROP_COUNT];

struct roadside {
	uint8_t prop;   /* enum prop */
	int32_t offset; /* sideways, from the middle of the road */
};

struct segment {
	int32_t y;     /* height at the start of the segment */
	int16_t curve; /* how much the road turns here, in 1/16; positive turns right */
	struct roadside roadside[MAX_ROADSIDE];
};

struct track {
	const char *name;
	const char *place;
	enum mood mood;
	struct segment *segments;
	int count;
	int32_t length; /* count * SEGMENT_LENGTH */
};

#define TRACK_COUNT 3

/* Builds every track. The result lives as long as the program. */
void tracks_build(struct track tracks[TRACK_COUNT]);

const struct segment *track_segment(const struct track *track, int64_t z);
/* Height of the road at z, between the heights of the segment's ends. */
int32_t track_height(const struct track *track, int64_t z);

#endif /* RACING_TRACK_H */
