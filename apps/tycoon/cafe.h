/* LAN Lounge's simulation: a cyber cafe, its machines, its customers and its money.
 *
 * Nothing here draws. Time moves one minute per cafe_tick(), and everything random comes from
 * the cafe's own generator, so the same seed and the same actions at the same minutes always
 * give the same game.
 */

#ifndef TYCOON_CAFE_H
#define TYCOON_CAFE_H

#include <stdbool.h>
#include <stdint.h>

#include "random.h"

#define FLOOR_MAX_WIDTH 12
#define FLOOR_MAX_DEPTH 8
#define VENUES 3
#define MAX_CUSTOMERS 160
#define MAX_TECHNICIANS 6
#define NOTES 5
#define NOTE_LENGTH 72

#define OPENING_MINUTE (9 * 60)
#define CLOSING_MINUTE (24 * 60)
#define LAST_DAY 60
#define GOAL_CENTS (10000 * 100)
#define OVERDRAFT_LIMIT_CENTS (-2000 * 100)
#define CONDITION_FULL 1000
#define REPUTATION_FULL 1000
#define MIN_PRICE_CENTS 100
#define MAX_PRICE_CENTS 2000
#define PRICE_STEP_CENTS 50
#define TECHNICIAN_WAGE_CENTS (50 * 100) /* a day */

enum item {
	ITEM_NONE,
	ITEM_OFFICE_PC,
	ITEM_GAMING_PC,
	ITEM_PRO_PC,
	ITEM_SNACK_BAR,
	ITEM_AIR_CONDITIONER,
	ITEM_PLANT,
	ITEM_SOFA,
	ITEM_KINDS,
};

enum tier { TIER_OFFICE, TIER_GAMING, TIER_PRO, TIERS };

enum machine_state { MACHINE_IDLE, MACHINE_BUSY, MACHINE_BROKEN, MACHINE_SERVICING };

enum customer_kind { CUSTOMER_CASUAL, CUSTOMER_GAMER, CUSTOMER_PRO, CUSTOMER_KINDS };

enum customer_state { CUSTOMER_GONE, CUSTOMER_WAITING, CUSTOMER_PLAYING };

enum event {
	EVENT_NONE,
	EVENT_HEATWAVE,     /* machines wear fast and people sweat without air conditioning */
	EVENT_TOURNAMENT,   /* twice the gamers and pros */
	EVENT_EXAMS,        /* half the casual visitors */
	EVENT_POWER_PRICES, /* power costs twice as much */
	EVENTS,
};

enum outcome { OUTCOME_PLAYING, OUTCOME_WON, OUTCOME_BANKRUPT, OUTCOME_OUT_OF_TIME };

/* What an action did. Anything but RESULT_DONE leaves the cafe as it was. */
enum result {
	RESULT_DONE,
	RESULT_NO_MONEY,
	RESULT_TILE_TAKEN,
	RESULT_NOTHING_THERE,
	RESULT_OUTSIDE,
	RESULT_IN_USE,
	RESULT_NOT_NEEDED,
	RESULT_LIMIT,
	RESULT_CLOSED,
};

struct item_info {
	const char *name;
	const char *about;
	int64_t price_cents;
	int32_t busy_watts;  /* machines in use; other items all day while open */
	int32_t idle_watts;  /* machines switched on but free */
	int32_t wear_per_hour; /* in use, out of CONDITION_FULL */
};

struct venue_info {
	const char *name;
	int width;
	int depth;
	int64_t cost_cents;    /* to move in */
	int64_t rent_cents;    /* every day */
	int32_t visitors_percent; /* how many people pass by and come in */
};

struct machine {
	uint8_t item;     /* enum item */
	uint8_t state;    /* enum machine_state */
	int16_t condition;
	int16_t work_left;  /* minutes of servicing or repair */
	int16_t work_total; /* minutes the current servicing or repair takes */
	int16_t customer;   /* index into customers, or -1 */
};

struct customer {
	uint8_t kind;     /* enum customer_kind */
	uint8_t state;    /* enum customer_state */
	uint8_t look;     /* which picture */
	int8_t x;
	int8_t y;
	int16_t budget_cents; /* per hour */
	int16_t minutes_left; /* waiting: patience; playing: time to stay */
	int16_t played;       /* minutes */
	int16_t waited;       /* minutes */
	bool interrupted;     /* their machine broke down */
};

struct day_report {
	int64_t play_cents;
	int64_t snack_cents;
	int64_t rent_cents;
	int64_t power_cents;
	int64_t wage_cents;
	int64_t parts_cents;
	int64_t interest_cents;
	int32_t served;
	int32_t snacks_sold;
	int32_t turned_away;
	int32_t breakdowns;
};

struct technician_job {
	int8_t x; /* -1 when free */
	int8_t y;
};

struct cafe {
	struct random random;
	int day;     /* from 1 */
	int minute;  /* of the day */
	bool day_over; /* closed for the night; cafe_next_day() opens again */
	int venue;
	struct machine floor[FLOOR_MAX_DEPTH][FLOOR_MAX_WIDTH];
	int64_t cash_cents;
	int32_t reputation;
	int32_t prices_cents[TIERS]; /* per hour */
	int technicians;
	struct technician_job jobs[MAX_TECHNICIANS];
	struct customer customers[MAX_CUSTOMERS];
	int64_t power_watt_minutes;
	enum event event;
	int event_days_left;
	enum outcome outcome;
	struct day_report today;
	struct day_report last_day;
	int64_t total_served;
	char notes[NOTES][NOTE_LENGTH]; /* newest first */
	int note_count;
};

extern const struct item_info item_infos[ITEM_KINDS];
extern const struct venue_info venue_infos[VENUES];
extern const char *const event_names[EVENTS];
extern const char *const event_abouts[EVENTS];

void cafe_new(struct cafe *cafe, uint32_t seed);
/* One minute. Does nothing once the day is over or the game has ended. */
void cafe_tick(struct cafe *cafe);
/* Opens the next morning after the day's report. */
void cafe_next_day(struct cafe *cafe);

int cafe_width(const struct cafe *cafe);
int cafe_depth(const struct cafe *cafe);
/* The tile where customers come in; nothing can be built on it. */
bool cafe_is_entrance(const struct cafe *cafe, int x, int y);
bool is_machine(enum item item);
enum tier machine_tier(enum item item);
int cafe_count_items(const struct cafe *cafe, enum item item);
int cafe_count_waiting(const struct cafe *cafe);
int cafe_count_playing(const struct cafe *cafe);
/* What selling the item would bring back. */
int64_t cafe_resale_cents(enum item item);
/* What upgrading a machine costs, or 0 if it is the best already. */
int64_t cafe_upgrade_cents(enum item item);
/* What servicing or repairing a machine costs in parts. */
int64_t cafe_repair_cents(const struct machine *machine);
/* What visitors of a kind will pay an hour at most, from the least to the most generous. */
void cafe_budget_range(enum customer_kind kind, int32_t *low_cents, int32_t *high_cents);
/* An air conditioner within reach of this tile. */
bool cafe_is_cooled(const struct cafe *cafe, int x, int y);

enum result cafe_buy(struct cafe *cafe, int x, int y, enum item item);
enum result cafe_sell(struct cafe *cafe, int x, int y);
enum result cafe_upgrade(struct cafe *cafe, int x, int y);
enum result cafe_repair(struct cafe *cafe, int x, int y);
enum result cafe_set_price(struct cafe *cafe, enum tier tier, int32_t cents);
enum result cafe_hire(struct cafe *cafe);
enum result cafe_dismiss(struct cafe *cafe);
enum result cafe_expand(struct cafe *cafe);

#endif /* TYCOON_CAFE_H */
