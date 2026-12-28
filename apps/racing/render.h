/* Drawing the race: the sky and scenery far away, the road, what stands beside it, the cars, and
 * the numbers on top. */

#ifndef RACING_RENDER_H
#define RACING_RENDER_H

#include <stdbool.h>

#include "draw.h"
#include "race.h"
#include "track.h"

#define SCREEN_WIDTH 640
#define SCREEN_HEIGHT 400
/* Where the sky meets flat ground, in rows from the top. */
#define HORIZON 176
#define BACKDROP_WIDTH 1280
#define SKY_HEIGHT (HORIZON + 24)
#define FAR_HEIGHT 112
#define NEAR_HEIGHT 72
/* How far below the horizon the bottoms of the far and near pictures stand. */
#define FAR_SINK 4
#define NEAR_SINK 8

/* Scenery far away, which only slides sideways in curves. */
struct backdrop {
	struct sprite sky;  /* opaque, from the top of the screen down past the horizon */
	struct sprite far;  /* standing on the horizon */
	struct sprite near; /* in front of `far` */
};

struct art {
	struct sprite props[PROP_COUNT];
	struct sprite player[3]; /* leaning left, straight, right */
	struct sprite rivals[RACERS - 1];
	struct backdrop backdrops[3]; /* one for each enum mood */
};

/* Where the camera is: it follows the player's car and remembers how far the scenery slid. */
struct view {
	int32_t sky_offset;  /* in 1/256 pixels */
	int32_t far_offset;
	int32_t near_offset;
	int64_t last_distance;
};

void art_load(struct art *art);
void backdrop_build(struct backdrop *backdrop, enum mood mood);

/* Follow the player's car since the last call. */
void view_follow(struct view *view, const struct race *race);
void view_reset(struct view *view, const struct race *race);

/* The world as the player sees it, without the numbers. */
void draw_world(const struct canvas *canvas, const struct art *art, const struct race *race,
		const struct view *view);
/* Lap, time, position, speed and boosts, plus the countdown and the finish banner. */
void draw_hud(const struct canvas *canvas, const struct race *race);

#endif /* RACING_RENDER_H */
