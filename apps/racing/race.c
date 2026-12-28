#include "race.h"

#include "trace.h"

#define BOOST_SPEED 14600
#define OFFROAD_SPEED 4200
#define BRAKING 9000          /* units per second per second */
#define SLOWING_DOWN 6000     /* above the top speed, for example on grass */
#define STEER_SPEED 5120      /* ROAD_EDGE units per second, at top speed and full lock */
#define STEER_RATE 24         /* how fast the wheels turn, per tick */
#define CENTRIFUGAL 1000      /* ROAD_EDGE units per second, for a curve of one at top speed */
#define FARTHEST_SIDE (ROAD_EDGE * 26 / 10)
#define CRASH_TICKS (TICKS_PER_SECOND * 9 / 10)
#define CRASH_SPEED 1500
#define BUMP_TICKS (TICKS_PER_SECOND / 4)
#define BOOST_TICKS (TICKS_PER_SECOND * 5 / 2)
#define DRAFT_GAP 1600        /* world units behind another car */
#define DRAFT_TICKS (TICKS_PER_SECOND * 5 / 4)
#define LOOK_AHEAD 40         /* segments that computer drivers look at */
#define AUTOPILOT_SKILL 240
#define AI_SIDE_SPEED 3600    /* ROAD_EDGE units per second */
#define RUBBER_BAND_GAP 4000  /* world units */

static int32_t clamp(int32_t value, int32_t low, int32_t high)
{
	return value < low ? low : value > high ? high : value;
}

static int32_t magnitude(int32_t value)
{
	return value < 0 ? -value : value;
}

int64_t ticks_to_ms(int64_t ticks)
{
	return ticks * 1000 / TICKS_PER_SECOND;
}

int64_t race_clock(const struct race *race)
{
	return race->ticks > COUNTDOWN_TICKS ? race->ticks - COUNTDOWN_TICKS : 0;
}

bool race_has_started(const struct race *race)
{
	return race->ticks >= COUNTDOWN_TICKS;
}

static int32_t world_x(int32_t x)
{
	return (int32_t)((int64_t)x * ROAD_HALF_WIDTH / ROAD_EDGE);
}

/* How far `ahead` is in front of `behind` along the loop, in world units, from -half a lap to
 * half a lap, whatever the laps. */
static int64_t gap(const struct race *race, const struct car *ahead, const struct car *behind)
{
	int64_t length = (int64_t)race->track->length * DISTANCE_ONE;
	int64_t difference = (ahead->distance - behind->distance) % length;

	if (difference < -length / 2)
		difference += length;
	else if (difference >= length / 2)
		difference -= length;
	return difference / DISTANCE_ONE;
}

void race_start(struct race *race, const struct track *track, int laps, bool autopilot)
{
	/* Starting grid: the player at the back, in the middle. */
	static const struct {
		int segments_behind;
		int32_t lane;
		int32_t skill;
	} grid[RACERS] = {
		{ 12, 0, AUTOPILOT_SKILL },
		{ 3, -ROAD_EDGE * 2 / 3, 236 },
		{ 6, ROAD_EDGE * 2 / 3, 229 },
		{ 9, -ROAD_EDGE * 2 / 3, 222 },
	};

	race->track = track;
	race->laps = laps;
	race->ticks = 0;
	race->autopilot = autopilot;
	for (int i = 0; i < RACERS; i++) {
		struct car empty = { 0 };
		struct car *car = &race->cars[i];

		*car = empty;
		car->distance = -(int64_t)grid[i].segments_behind * SEGMENT_LENGTH * DISTANCE_ONE;
		car->x = grid[i].lane;
		car->lane = grid[i].lane;
		car->skill = grid[i].skill;
		car->boost_charges = 1;
		car->finished_at = -1;
	}
}

static int32_t acceleration(int32_t speed)
{
	return 3000 - speed / 6;
}

static void move_along(struct car *car)
{
	car->distance += (int64_t)car->speed * DISTANCE_ONE / TICKS_PER_SECOND;
}

/* Speed changes towards `top`, by braking or by the engine. */
static void change_speed(struct car *car, int32_t top, bool brake, int boost)
{
	if (brake)
		car->speed -= BRAKING / TICKS_PER_SECOND;
	else if (car->speed < top)
		car->speed = clamp(car->speed + acceleration(car->speed) * boost / TICKS_PER_SECOND,
				   0, top);
	if (car->speed > top)
		car->speed = clamp(car->speed - SLOWING_DOWN / TICKS_PER_SECOND, top, car->speed);
	car->speed = clamp(car->speed, 0, BOOST_SPEED);
}

static void spin(struct car *car)
{
	int side = car->x < 0 ? -1 : 1;

	car->crash_ticks--;
	car->speed -= car->speed / 24;
	car->steer = 0;
	/* Back towards the road, to carry on from its edge. */
	car->x += (side * ROAD_EDGE * 9 / 10 - car->x) / 16;
}

static void steer_player(struct car *car, const struct race_controls *controls)
{
	int32_t wanted = clamp(controls->steer, -STEER_FULL, STEER_FULL);

	car->steer = clamp(wanted, car->steer - STEER_RATE, car->steer + STEER_RATE);
	car->x += (int32_t)((int64_t)car->steer * STEER_SPEED * car->speed /
			    ((int64_t)STEER_FULL * MAX_SPEED * TICKS_PER_SECOND));
}

static void push_outwards(struct race *race, struct car *car)
{
	int32_t curve = track_segment(race->track, car->distance / DISTANCE_ONE)->curve;

	car->x -= (int32_t)((int64_t)curve * car->speed * car->speed * CENTRIFUGAL /
			    ((int64_t)CURVE_ONE * MAX_SPEED * MAX_SPEED * TICKS_PER_SECOND));
}

static bool off_road(const struct car *car)
{
	return magnitude(car->x) > ROAD_EDGE;
}

/* A crash into something beside the road, in the segment the car is on. */
static bool hits_roadside(const struct race *race, const struct car *car)
{
	const struct segment *segment = track_segment(race->track, car->distance / DISTANCE_ONE);

	if (!off_road(car))
		return false;
	for (int i = 0; i < MAX_ROADSIDE; i++) {
		const struct roadside *roadside = &segment->roadside[i];
		int32_t solid = prop_shapes[roadside->prop].solid_half;

		if (roadside->prop != PROP_NONE && solid &&
		    magnitude(world_x(car->x) - world_x(roadside->offset)) < solid + CAR_HALF_WIDTH)
			return true;
	}
	return false;
}

static void drive_player(struct race *race, const struct race_controls *controls)
{
	struct car *car = &race->cars[PLAYER];
	int32_t top = car->boost_ticks ? BOOST_SPEED : MAX_SPEED;

	if (car->crash_ticks) {
		spin(car);
		return;
	}
	if (controls->boost && car->boost_charges && !car->boost_ticks) {
		car->boost_charges--;
		car->boost_ticks = BOOST_TICKS;
	}
	if (off_road(car))
		top = OFFROAD_SPEED;
	car->braking = controls->brake;
	change_speed(car, top, controls->brake, car->boost_ticks ? 2 : 1);
	steer_player(car, controls);
	push_outwards(race, car);
	car->x = clamp(car->x, -FARTHEST_SIDE, FARTHEST_SIDE);
	if (hits_roadside(race, car)) {
		car->crash_ticks = CRASH_TICKS;
		car->speed = car->speed < CRASH_SPEED ? car->speed : CRASH_SPEED;
		car->boost_ticks = 0;
		TRACE("crash", car->distance / DISTANCE_ONE);
	}
}

/* The sharpest curve a little way ahead, as a computer driver sees it. */
static int32_t sharpest_curve_ahead(const struct race *race, const struct car *car)
{
	int32_t sharpest = 0;
	int64_t z = car->distance / DISTANCE_ONE;

	for (int i = 0; i < LOOK_AHEAD; i++) {
		int32_t curve = magnitude(track_segment(race->track, z + i * SEGMENT_LENGTH)->curve);

		sharpest = curve > sharpest ? curve : sharpest;
	}
	return sharpest;
}

static int32_t computer_top_speed(const struct race *race, int index)
{
	const struct car *car = &race->cars[index];
	int32_t sharpest = sharpest_curve_ahead(race, car);
	int32_t top = car->skill * MAX_SPEED / 256;

	if (sharpest >= 5 * CURVE_ONE)
		top = top * 87 / 100;
	else if (sharpest >= 4 * CURVE_ONE)
		top = top * 94 / 100;
	if (index != PLAYER && !race->autopilot && race->cars[PLAYER].finished_at < 0) {
		/* A little help or hindrance keeps the race close. */
		int64_t lead = gap(race, car, &race->cars[PLAYER]);

		if (lead > RUBBER_BAND_GAP)
			top = top * 96 / 100;
		else if (lead < -RUBBER_BAND_GAP)
			top = top * 105 / 100;
	}
	return top;
}

/* Where a computer driver wants to be sideways: its lane, cutting into curves, and around any
 * slower car just ahead. */
static int32_t computer_line(const struct race *race, int index)
{
	const struct car *car = &race->cars[index];
	int32_t curve = track_segment(race->track, car->distance / DISTANCE_ONE + 8 * SEGMENT_LENGTH)->curve;
	int32_t wanted = car->lane + curve * 40;

	for (int other = 0; other < RACERS; other++) {
		const struct car *them = &race->cars[other];
		int64_t ahead = gap(race, them, car);

		if (other == index || ahead <= 0 || ahead > 10 * SEGMENT_LENGTH ||
		    them->speed >= car->speed || magnitude(them->x - wanted) > ROAD_EDGE * 7 / 10)
			continue;
		wanted = them->x > 0 ? them->x - ROAD_EDGE * 8 / 10 : them->x + ROAD_EDGE * 8 / 10;
	}
	return clamp(wanted, -ROAD_EDGE * 8 / 10, ROAD_EDGE * 8 / 10);
}

static void drive_computer(struct race *race, int index)
{
	struct car *car = &race->cars[index];
	int32_t wanted = computer_line(race, index);
	int32_t step = AI_SIDE_SPEED / TICKS_PER_SECOND;
	int32_t top = computer_top_speed(race, index);

	car->braking = car->speed > top + 800;
	change_speed(car, top, false, 1);
	car->x = clamp(wanted, car->x - step, car->x + step);
	car->steer = clamp((wanted - car->x) / 4, -STEER_FULL, STEER_FULL);
}

static bool side_by_side(const struct car *a, const struct car *b)
{
	return magnitude(world_x(a->x) - world_x(b->x)) < 2 * CAR_HALF_WIDTH;
}

/* A faster car that runs into the back of a slower one loses its speed and drops behind. */
static void bump(struct race *race, struct car *behind, const struct car *ahead)
{
	int64_t overlap = gap(race, ahead, behind);

	if (overlap < 0 || overlap >= CAR_LENGTH || behind->speed <= ahead->speed ||
	    !side_by_side(behind, ahead))
		return;
	behind->speed = ahead->speed * 9 / 10;
	behind->distance -= (CAR_LENGTH - overlap) * DISTANCE_ONE;
	behind->x += behind->x < ahead->x ? -ROAD_EDGE / 12 : ROAD_EDGE / 12;
	behind->bump_ticks = BUMP_TICKS;
}

static void fill_boost_by_drafting(struct race *race)
{
	struct car *car = &race->cars[PLAYER];
	bool drafting = false;

	for (int other = 1; other < RACERS; other++) {
		int64_t ahead = gap(race, &race->cars[other], car);

		if (ahead > CAR_LENGTH && ahead < DRAFT_GAP && side_by_side(car, &race->cars[other]) &&
		    car->speed > MAX_SPEED / 2)
			drafting = true;
	}
	car->draft_ticks = drafting ? car->draft_ticks + 1 : 0;
	if (car->draft_ticks >= DRAFT_TICKS) {
		car->draft_ticks = 0;
		if (car->boost_charges < BOOST_CHARGES)
			car->boost_charges++;
	}
}

static void count_laps(struct race *race, int index)
{
	struct car *car = &race->cars[index];
	int64_t lap_length = (int64_t)race->track->length * DISTANCE_ONE;
	int64_t now = race_clock(race);

	if (car->finished_at >= 0 || car->distance < (int64_t)(car->laps_done + 1) * lap_length)
		return;
	car->last_lap = now - car->lap_started;
	if (!car->best_lap || car->last_lap < car->best_lap)
		car->best_lap = car->last_lap;
	car->laps_done++;
	car->lap_started = now;
	if (car->boost_charges < BOOST_CHARGES)
		car->boost_charges++;
	if (index == PLAYER) {
		TRACE("lap", car->laps_done);
		TRACE("lap_ms", ticks_to_ms(car->last_lap));
	}
	if (car->laps_done == race->laps) {
		car->finished_at = now;
		if (index == PLAYER) {
			race->autopilot = true;
			TRACE("finish_ms", ticks_to_ms(now));
		}
	}
}

static void tick_timers(struct car *car)
{
	car->bump_ticks -= car->bump_ticks > 0;
	car->boost_ticks -= car->boost_ticks > 0;
}

void race_step(struct race *race, const struct race_controls *controls)
{
	race->ticks++;
	if (!race_has_started(race))
		return;
	for (int i = 0; i < RACERS; i++) {
		tick_timers(&race->cars[i]);
		if (i == PLAYER && !race->autopilot)
			drive_player(race, controls);
		else
			drive_computer(race, i);
	}
	for (int i = 0; i < RACERS; i++) {
		for (int other = 0; other < RACERS; other++) {
			if (other != i)
				bump(race, &race->cars[i], &race->cars[other]);
		}
	}
	for (int i = 0; i < RACERS; i++) {
		move_along(&race->cars[i]);
		count_laps(race, i);
	}
	fill_boost_by_drafting(race);
}

static bool ranks_before(const struct car *a, const struct car *b)
{
	if (a->finished_at >= 0 || b->finished_at >= 0)
		return b->finished_at < 0 || (a->finished_at >= 0 && a->finished_at < b->finished_at);
	return a->distance > b->distance;
}

int race_position(const struct race *race, int car)
{
	int position = 1;

	for (int other = 0; other < RACERS; other++) {
		if (other != car && ranks_before(&race->cars[other], &race->cars[car]))
			position++;
	}
	return position;
}

bool race_all_finished(const struct race *race)
{
	for (int i = 0; i < RACERS; i++) {
		if (race->cars[i].finished_at < 0)
			return false;
	}
	return true;
}

void race_run_to_end(struct race *race, int64_t max_ticks)
{
	struct race_controls none = { 0, false, false };

	race->autopilot = true;
	while (!race_all_finished(race) && max_ticks-- > 0)
		race_step(race, &none);
}
