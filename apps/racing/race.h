/* The race itself, without any drawing: cars, laps, times and positions.
 *
 * The race moves in fixed steps of 1/TICKS_PER_SECOND seconds whatever the frame rate, so the
 * same driving gives the same times on every computer.
 */

#ifndef RACING_RACE_H
#define RACING_RACE_H

#include <stdbool.h>
#include <stdint.h>

#include "track.h"

#define TICKS_PER_SECOND 120
#define RACERS 4 /* the player is car 0 */
#define PLAYER 0
#define COUNTDOWN_TICKS (3 * TICKS_PER_SECOND)
#define MAX_SPEED 12000 /* world units per second */
#define BOOST_CHARGES 3
#define STEER_FULL 256
/* Distances are in 1/256 world units. */
#define DISTANCE_ONE 256
#define CAR_HALF_WIDTH 325 /* world units */
#define CAR_LENGTH 300     /* world units */

struct car {
	int64_t distance;   /* from the start line; negative on the starting grid */
	int32_t x;          /* sideways, in ROAD_EDGE units */
	int32_t speed;      /* world units per second */
	int32_t steer;      /* -STEER_FULL (left) to STEER_FULL (right), as the wheels are now */
	int32_t skill;      /* computer cars: share of MAX_SPEED they aim for, in 1/256 */
	int32_t lane;       /* computer cars: where on the road they like to drive */
	int crash_ticks;    /* > 0 while spinning after hitting something beside the road */
	int bump_ticks;     /* > 0 just after touching another car */
	int boost_ticks;    /* > 0 while the boost lasts */
	int boost_charges;
	int draft_ticks;    /* time spent in another car's slipstream */
	int laps_done;
	int64_t lap_started;  /* race ticks */
	int64_t last_lap;     /* ticks, 0 before the first lap */
	int64_t best_lap;     /* ticks, 0 before the first lap */
	int64_t finished_at;  /* race ticks, or -1 */
	bool braking;
};

/* What the player asks for during one tick. */
struct race_controls {
	int32_t steer; /* -STEER_FULL to STEER_FULL */
	bool brake;
	bool boost;    /* fire a boost, if there is a charge */
};

struct race {
	const struct track *track;
	int laps;
	int64_t ticks;   /* since the countdown began */
	bool autopilot;  /* the player's car drives itself: the demo, and after the finish */
	struct car cars[RACERS];
};

void race_start(struct race *race, const struct track *track, int laps, bool autopilot);
void race_step(struct race *race, const struct race_controls *controls);

/* Ticks since the start signal, 0 during the countdown. */
int64_t race_clock(const struct race *race);
bool race_has_started(const struct race *race);
/* 1 for the leader. Finished cars rank by finishing time, the others by distance. */
int race_position(const struct race *race, int car);
bool race_all_finished(const struct race *race);
/* Lets the computer drive every car until all have finished, at most `max_ticks` more ticks. */
void race_run_to_end(struct race *race, int64_t max_ticks);
int64_t ticks_to_ms(int64_t ticks);

#endif /* RACING_RACE_H */
