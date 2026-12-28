#include "cafe.h"

#include "text.h"

#define POWER_CENTS_PER_KWH 40
#define LIGHTS_WATTS 300               /* for each size of venue */
#define INTEREST_PERCENT 1             /* a day, on money owed */
#define SNACK_CHANCE_PERCENT 45
#define SNACK_PROFIT_PERCENT 50
#define SNACKS_PER_BAR 45              /* a day */
#define COOLING_REACH 3                /* tiles, in each direction */
#define PLANT_REACH 2
#define QUEUE_BASE 3
#define QUEUE_PER_SOFA 2
#define QUEUE_MAX 20
#define REPAIR_MINUTES 40
#define SERVICE_MINUTES 15
#define REPAIR_PERCENT 10              /* of the machine's price, in parts */
#define SERVICE_PERCENT 3
#define RESALE_PERCENT 40
#define SERVICE_BELOW 950              /* condition that is worth servicing by hand */
#define TECHNICIAN_SERVICE_BELOW 550
#define EVENT_CHANCE_PERCENT 20
#define FIRST_EVENT_DAY 4
#define STARTING_CASH_CENTS (1500 * 100)
#define STARTING_REPUTATION 500
#define NOTHING_SUITABLE_REPUTATION 0 /* nothing they would use, or all too dear */
#define WALKED_OUT_REPUTATION 1         /* waited until they gave up */
#define SATISFIED 62                   /* satisfaction that leaves the cafe's name as it is */
#define BREAKDOWN_ODDS 100000000       /* (CONDITION_FULL - condition)^2 in this, per minute */

const struct item_info item_infos[ITEM_KINDS] = {
	[ITEM_OFFICE_PC] = { "Office PC", "Cheap and simple. Fine for email and homework.", 150 * 100, 200,
			     40, 26 },
	[ITEM_GAMING_PC] = { "Gaming PC", "Fast graphics. Gamers will not sit at anything less.",
			     400 * 100, 420, 60, 22 },
	[ITEM_PRO_PC] = { "Pro rig", "Top of the range. The only thing pros play on.", 900 * 100, 700,
			  90, 18 },
	[ITEM_SNACK_BAR] = { "Snack bar", "Players buy drinks and crisps on the way out.", 600 * 100,
			     600, 0, 0 },
	[ITEM_AIR_CONDITIONER] = { "Air conditioner",
				   "Keeps machines 3 tiles around it cool: they wear half as fast.",
				   400 * 100, 1500, 0, 0 },
	[ITEM_PLANT] = { "Plant", "Makes the place nicer for anyone within 2 tiles.", 60 * 100, 0, 0, 0 },
	[ITEM_SOFA] = { "Sofa", "Seats 2 more waiting people, who then wait longer.", 250 * 100, 0, 0,
			0 },
};

const struct venue_info venue_infos[VENUES] = {
	{ "Back room", 6, 5, 0, 40 * 100, 100 },
	{ "Shopfront", 9, 6, 2500 * 100, 100 * 100, 170 },
	{ "Grand hall", 12, 8, 6000 * 100, 200 * 100, 260 },
};

const char *const event_names[EVENTS] = {
	[EVENT_NONE] = "",
	[EVENT_HEATWAVE] = "Heatwave",
	[EVENT_TOURNAMENT] = "Tournament",
	[EVENT_EXAMS] = "Exam week",
	[EVENT_POWER_PRICES] = "Power price spike",
};

const char *const event_abouts[EVENTS] = {
	[EVENT_NONE] = "",
	[EVENT_HEATWAVE] = "Machines without air conditioning wear out twice as fast.",
	[EVENT_TOURNAMENT] = "Twice as many gamers and pros come by.",
	[EVENT_EXAMS] = "Students are revising: half the casual visitors.",
	[EVENT_POWER_PRICES] = "Electricity costs twice as much.",
};

/* People who come in each hour, in tenths, for a venue at 100%: quiet mornings, a lunch bump,
 * the after-school rush and the evening rush. */
static const int32_t visitors_per_hour[24] = {
	0, 0, 0, 0, 0, 0, 0, 0, 0, 20, 30, 40, 60, 60, 45, 60, 100, 120, 120, 150, 160, 150, 100, 60,
};

struct customer_profile {
	int16_t budget_low;
	int16_t budget_high;
	int16_t stay_low;
	int16_t stay_high;
	enum tier lowest_tier;
};

static const struct customer_profile profiles[CUSTOMER_KINDS] = {
	[CUSTOMER_CASUAL] = { 250, 650, 60, 150, TIER_OFFICE },
	[CUSTOMER_GAMER] = { 500, 1000, 90, 210, TIER_GAMING },
	[CUSTOMER_PRO] = { 800, 1600, 120, 300, TIER_PRO },
};

void cafe_budget_range(enum customer_kind kind, int32_t *low_cents, int32_t *high_cents)
{
	*low_cents = profiles[kind].budget_low;
	*high_cents = profiles[kind].budget_high;
}

static int32_t clamp(int32_t value, int32_t low, int32_t high)
{
	return value < low ? low : value > high ? high : value;
}

static void add_note(struct cafe *cafe, const char *note)
{
	for (int i = NOTES - 1; i > 0; i--) {
		for (int c = 0; c < NOTE_LENGTH; c++)
			cafe->notes[i][c] = cafe->notes[i - 1][c];
	}
	for (int c = 0; c < NOTE_LENGTH; c++) {
		cafe->notes[0][c] = note[c];
		if (!note[c])
			break;
	}
	cafe->notes[0][NOTE_LENGTH - 1] = '\0';
	cafe->note_count += cafe->note_count < NOTES;
}

int cafe_width(const struct cafe *cafe)
{
	return venue_infos[cafe->venue].width;
}

int cafe_depth(const struct cafe *cafe)
{
	return venue_infos[cafe->venue].depth;
}

bool cafe_is_entrance(const struct cafe *cafe, int x, int y)
{
	return x == 0 && y == cafe_depth(cafe) - 1;
}

static bool inside(const struct cafe *cafe, int x, int y)
{
	return x >= 0 && y >= 0 && x < cafe_width(cafe) && y < cafe_depth(cafe);
}

bool is_machine(enum item item)
{
	return item == ITEM_OFFICE_PC || item == ITEM_GAMING_PC || item == ITEM_PRO_PC;
}

enum tier machine_tier(enum item item)
{
	return item == ITEM_PRO_PC ? TIER_PRO : item == ITEM_GAMING_PC ? TIER_GAMING : TIER_OFFICE;
}

int cafe_count_items(const struct cafe *cafe, enum item item)
{
	int count = 0;

	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++)
			count += cafe->floor[y][x].item == item;
	}
	return count;
}

static int count_customers(const struct cafe *cafe, enum customer_state state)
{
	int count = 0;

	for (int i = 0; i < MAX_CUSTOMERS; i++)
		count += cafe->customers[i].state == state;
	return count;
}

int cafe_count_waiting(const struct cafe *cafe)
{
	return count_customers(cafe, CUSTOMER_WAITING);
}

int cafe_count_playing(const struct cafe *cafe)
{
	return count_customers(cafe, CUSTOMER_PLAYING);
}

int64_t cafe_resale_cents(enum item item)
{
	return item_infos[item].price_cents * RESALE_PERCENT / 100;
}

int64_t cafe_upgrade_cents(enum item item)
{
	if (item != ITEM_OFFICE_PC && item != ITEM_GAMING_PC)
		return 0;
	return item_infos[item + 1].price_cents - cafe_resale_cents(item);
}

int64_t cafe_repair_cents(const struct machine *machine)
{
	int percent = machine->state == MACHINE_BROKEN ? REPAIR_PERCENT : SERVICE_PERCENT;

	return item_infos[machine->item].price_cents * percent / 100;
}

static bool near_item(const struct cafe *cafe, int x, int y, enum item item, int reach)
{
	for (int dy = -reach; dy <= reach; dy++) {
		for (int dx = -reach; dx <= reach; dx++) {
			if (inside(cafe, x + dx, y + dy) && cafe->floor[y + dy][x + dx].item == item)
				return true;
		}
	}
	return false;
}

bool cafe_is_cooled(const struct cafe *cafe, int x, int y)
{
	return near_item(cafe, x, y, ITEM_AIR_CONDITIONER, COOLING_REACH);
}

static int plants_near(const struct cafe *cafe, int x, int y)
{
	int count = 0;

	for (int dy = -PLANT_REACH; dy <= PLANT_REACH; dy++) {
		for (int dx = -PLANT_REACH; dx <= PLANT_REACH; dx++) {
			if (inside(cafe, x + dx, y + dy))
				count += cafe->floor[y + dy][x + dx].item == ITEM_PLANT;
		}
	}
	return count;
}

static void change_reputation(struct cafe *cafe, int32_t change)
{
	cafe->reputation = clamp(cafe->reputation + change, 0, REPUTATION_FULL);
}

void cafe_new(struct cafe *cafe, uint32_t seed)
{
	static const struct cafe empty;

	*cafe = empty;
	random_seed(&cafe->random, seed);
	cafe->day = 1;
	cafe->minute = OPENING_MINUTE;
	cafe->cash_cents = STARTING_CASH_CENTS;
	cafe->reputation = STARTING_REPUTATION;
	cafe->prices_cents[TIER_OFFICE] = 400;
	cafe->prices_cents[TIER_GAMING] = 600;
	cafe->prices_cents[TIER_PRO] = 1000;
	for (int y = 0; y < FLOOR_MAX_DEPTH; y++) {
		for (int x = 0; x < FLOOR_MAX_WIDTH; x++)
			cafe->floor[y][x].customer = -1;
	}
	for (int i = 0; i < MAX_TECHNICIANS; i++)
		cafe->jobs[i].x = -1;
	cafe->floor[1][1].item = ITEM_OFFICE_PC;
	cafe->floor[1][3].item = ITEM_OFFICE_PC;
	cafe->floor[1][1].condition = CONDITION_FULL;
	cafe->floor[1][3].condition = CONDITION_FULL;
	add_note(cafe, "Welcome to LAN Lounge. Two old office PCs are ready for customers.");
}

/* -- Customers ---------------------------------------------------------------------------- */

static bool suits(const struct cafe *cafe, const struct customer *customer, enum item item)
{
	enum tier tier = machine_tier(item);

	return is_machine(item) && tier >= profiles[customer->kind].lowest_tier &&
	       cafe->prices_cents[tier] <= customer->budget_cents;
}

/* The best free machine this customer would use, by tier. Returns false if there is none. */
static bool find_seat(const struct cafe *cafe, const struct customer *customer, int *seat_x, int *seat_y)
{
	int best_tier = -1;

	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			const struct machine *machine = &cafe->floor[y][x];

			if (machine->state != MACHINE_IDLE || !suits(cafe, customer, machine->item) ||
			    (int)machine_tier(machine->item) <= best_tier)
				continue;
			best_tier = (int)machine_tier(machine->item);
			*seat_x = x;
			*seat_y = y;
		}
	}
	return best_tier >= 0;
}

/* A machine this customer would use exists, even if it is taken or broken. */
static bool any_suitable(const struct cafe *cafe, const struct customer *customer)
{
	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			if (suits(cafe, customer, cafe->floor[y][x].item))
				return true;
		}
	}
	return false;
}

static void seat(struct cafe *cafe, int index, int x, int y)
{
	struct customer *customer = &cafe->customers[index];
	const struct customer_profile *profile = &profiles[customer->kind];

	customer->state = CUSTOMER_PLAYING;
	customer->x = (int8_t)x;
	customer->y = (int8_t)y;
	customer->minutes_left = (int16_t)random_between(&cafe->random, profile->stay_low, profile->stay_high);
	customer->played = 0;
	cafe->floor[y][x].state = MACHINE_BUSY;
	cafe->floor[y][x].customer = (int16_t)index;
}

static int queue_room(const struct cafe *cafe)
{
	int room = QUEUE_BASE + QUEUE_PER_SOFA * cafe_count_items(cafe, ITEM_SOFA);

	return room < QUEUE_MAX ? room : QUEUE_MAX;
}

static void turn_away(struct cafe *cafe, int32_t reputation_loss)
{
	cafe->today.turned_away++;
	change_reputation(cafe, -reputation_loss);
}

static void arrive(struct cafe *cafe, enum customer_kind kind)
{
	const struct customer_profile *profile = &profiles[kind];
	struct customer customer = { 0 };
	int x = 0;
	int y = 0;
	int free = -1;

	customer.kind = (uint8_t)kind;
	customer.look = (uint8_t)random_below(&cafe->random, 6);
	customer.budget_cents = (int16_t)random_between(&cafe->random, profile->budget_low, profile->budget_high);
	for (int i = 0; i < MAX_CUSTOMERS && free < 0; i++) {
		if (cafe->customers[i].state == CUSTOMER_GONE)
			free = i;
	}
	if (free < 0 || !any_suitable(cafe, &customer)) {
		turn_away(cafe, NOTHING_SUITABLE_REPUTATION);
		return;
	}
	cafe->customers[free] = customer;
	if (find_seat(cafe, &customer, &x, &y)) {
		seat(cafe, free, x, y);
		return;
	}
	if (cafe_count_waiting(cafe) >= queue_room(cafe)) {
		/* A full queue puts people off without hurting the cafe's name. */
		cafe->customers[free].state = CUSTOMER_GONE;
		turn_away(cafe, 0);
		return;
	}
	cafe->customers[free].state = CUSTOMER_WAITING;
	cafe->customers[free].minutes_left = (int16_t)random_between(&cafe->random, 25, 45);
	if (cafe_count_items(cafe, ITEM_SOFA))
		cafe->customers[free].minutes_left += cafe->customers[free].minutes_left / 2;
}

/* Share of visitors of each kind, in percent: more pros come as the cafe's name grows. */
static int32_t kind_percent(const struct cafe *cafe, enum customer_kind kind)
{
	int32_t pros = 5 + cafe->reputation / 50;

	return kind == CUSTOMER_PRO ? pros : kind == CUSTOMER_GAMER ? 30 : 70 - pros;
}

/* Tenths of people of one kind expected this hour. */
static int32_t expected_visitors(const struct cafe *cafe, enum customer_kind kind)
{
	int32_t weekday = (cafe->day - 1) % 7;
	int32_t tenths = visitors_per_hour[cafe->minute / 60] * kind_percent(cafe, kind);

	tenths = tenths * venue_infos[cafe->venue].visitors_percent / 100;
	tenths = tenths * (400 + cafe->reputation * 6 / 5) / 1000;
	if (weekday >= 5)
		tenths = tenths * 14 / 10;
	if (cafe->event == EVENT_EXAMS && kind == CUSTOMER_CASUAL)
		tenths /= 2;
	if (cafe->event == EVENT_TOURNAMENT && kind != CUSTOMER_CASUAL)
		tenths *= 2;
	return tenths / 100;
}

static void let_people_in(struct cafe *cafe)
{
	/* A chance every minute for each kind: expected tenths an hour / 600. */
	for (int kind = 0; kind < CUSTOMER_KINDS; kind++) {
		if ((int32_t)random_below(&cafe->random, 600) < expected_visitors(cafe, (enum customer_kind)kind))
			arrive(cafe, (enum customer_kind)kind);
	}
}

static int satisfaction(const struct cafe *cafe, const struct customer *customer)
{
	enum tier tier = machine_tier(cafe->floor[customer->y][customer->x].item);
	int32_t price = cafe->prices_cents[tier];
	int plants = plants_near(cafe, customer->x, customer->y);
	bool cooled = cafe_is_cooled(cafe, customer->x, customer->y);
	int score = 60;

	score += 8 * (int)(tier - profiles[customer->kind].lowest_tier);
	score += (int)((customer->budget_cents - price) * 20 / customer->budget_cents);
	score += cooled ? 8 : cafe->event == EVENT_HEATWAVE ? -12 : 0;
	score += 3 * (plants < 3 ? plants : 3);
	score -= customer->waited / 3 < 20 ? customer->waited / 3 : 20;
	score -= customer->interrupted ? 45 : 0;
	return score;
}

static void sell_snacks(struct cafe *cafe)
{
	int bars = cafe_count_items(cafe, ITEM_SNACK_BAR);
	int32_t spent;

	if (!bars || cafe->today.snacks_sold >= bars * SNACKS_PER_BAR ||
	    (int32_t)random_below(&cafe->random, 100) >= SNACK_CHANCE_PERCENT)
		return;
	spent = random_between(&cafe->random, 150, 450);
	cafe->today.snacks_sold++;
	cafe->today.snack_cents += spent * SNACK_PROFIT_PERCENT / 100;
}

/* The customer at this index pays for the time played and goes. */
static void leave(struct cafe *cafe, int index)
{
	struct customer *customer = &cafe->customers[index];
	struct machine *machine = &cafe->floor[customer->y][customer->x];
	int64_t bill = (int64_t)cafe->prices_cents[machine_tier(machine->item)] * customer->played / 60;

	cafe->today.play_cents += bill;
	cafe->cash_cents += bill;
	cafe->today.served++;
	cafe->total_served++;
	change_reputation(cafe, (satisfaction(cafe, customer) - SATISFIED) / 4);
	if (!customer->interrupted) {
		int64_t before = cafe->today.snack_cents;

		sell_snacks(cafe);
		cafe->cash_cents += cafe->today.snack_cents - before;
	}
	if (machine->state == MACHINE_BUSY)
		machine->state = MACHINE_IDLE;
	machine->customer = -1;
	customer->state = CUSTOMER_GONE;
}

static void serve_queue(struct cafe *cafe)
{
	/* The longest-waiting customer first. */
	for (;;) {
		int first = -1;
		int x = 0;
		int y = 0;

		for (int i = 0; i < MAX_CUSTOMERS; i++) {
			const struct customer *customer = &cafe->customers[i];

			if (customer->state == CUSTOMER_WAITING && find_seat(cafe, customer, &x, &y) &&
			    (first < 0 || customer->waited > cafe->customers[first].waited))
				first = i;
		}
		if (first < 0)
			return;
		find_seat(cafe, &cafe->customers[first], &x, &y);
		seat(cafe, first, x, y);
	}
}

static void update_customers(struct cafe *cafe)
{
	for (int i = 0; i < MAX_CUSTOMERS; i++) {
		struct customer *customer = &cafe->customers[i];

		if (customer->state == CUSTOMER_WAITING) {
			customer->waited++;
			if (--customer->minutes_left <= 0) {
				/* Only some of them tell their friends. */
				customer->state = CUSTOMER_GONE;
				turn_away(cafe, random_below(&cafe->random, 2) ? WALKED_OUT_REPUTATION : 0);
			}
		} else if (customer->state == CUSTOMER_PLAYING) {
			customer->played++;
			if (--customer->minutes_left <= 0)
				leave(cafe, i);
		}
	}
}

/* -- Machines ----------------------------------------------------------------------------- */

static bool starts_with_vowel(const char *word)
{
	for (const char *vowel = "AEIOU"; *vowel; vowel++) {
		if (word[0] == *vowel)
			return true;
	}
	return false;
}

static void break_down(struct cafe *cafe, int x, int y)
{
	struct machine *machine = &cafe->floor[y][x];
	struct text note;

	if (machine->customer >= 0) {
		cafe->customers[machine->customer].interrupted = true;
		leave(cafe, machine->customer);
	}
	machine->state = MACHINE_BROKEN;
	cafe->today.breakdowns++;
	text_clear(&note);
	text_add(&note, starts_with_vowel(item_infos[machine->item].name) ? "An " : "A ");
	text_add(&note, item_infos[machine->item].name);
	text_add(&note, " broke down. Select it and press R to repair it.");
	add_note(cafe, note.chars);
}

static void wear(struct cafe *cafe, int x, int y)
{
	struct machine *machine = &cafe->floor[y][x];
	int32_t per_hour = item_infos[machine->item].wear_per_hour;
	int32_t damage;

	if (cafe_is_cooled(cafe, x, y))
		per_hour /= 2;
	else if (cafe->event == EVENT_HEATWAVE)
		per_hour *= 2;
	/* Whole points a minute, and the rest by chance, so that wear adds up exactly on average. */
	machine->condition -= (int16_t)(per_hour / 60 + ((int32_t)random_below(&cafe->random, 60) < per_hour % 60));
	machine->condition = (int16_t)clamp(machine->condition, 0, CONDITION_FULL);
	damage = CONDITION_FULL - machine->condition;
	if ((int64_t)random_below(&cafe->random, BREAKDOWN_ODDS) < (int64_t)damage * damage)
		break_down(cafe, x, y);
}

static void finish_work(struct machine *machine)
{
	machine->state = MACHINE_IDLE;
	machine->condition = CONDITION_FULL;
}

static void update_machines(struct cafe *cafe)
{
	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			struct machine *machine = &cafe->floor[y][x];

			if (machine->state == MACHINE_BUSY)
				wear(cafe, x, y);
			else if (machine->state == MACHINE_SERVICING && --machine->work_left <= 0)
				finish_work(machine);
		}
	}
}

static void start_work(struct cafe *cafe, struct machine *machine)
{
	bool broken = machine->state == MACHINE_BROKEN;

	cafe->today.parts_cents += cafe_repair_cents(machine);
	cafe->cash_cents -= cafe_repair_cents(machine);
	machine->work_left = broken ? REPAIR_MINUTES : SERVICE_MINUTES;
	machine->work_total = machine->work_left;
	machine->state = MACHINE_SERVICING;
}

/* The machine a technician should see to next: anything broken, then the most worn. */
static bool find_job(const struct cafe *cafe, int *job_x, int *job_y)
{
	int32_t worst = CONDITION_FULL + 1;

	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			const struct machine *machine = &cafe->floor[y][x];
			bool broken = machine->state == MACHINE_BROKEN;
			bool worn = machine->state == MACHINE_IDLE && machine->condition < TECHNICIAN_SERVICE_BELOW;
			int32_t urgency = broken ? -1 : machine->condition;

			if (!is_machine(machine->item) || !(broken || worn) || urgency >= worst)
				continue;
			worst = urgency;
			*job_x = x;
			*job_y = y;
		}
	}
	return worst <= CONDITION_FULL;
}

static void update_technicians(struct cafe *cafe)
{
	for (int i = 0; i < cafe->technicians; i++) {
		struct technician_job *job = &cafe->jobs[i];
		int x;
		int y;

		if (job->x >= 0 && cafe->floor[job->y][job->x].state == MACHINE_SERVICING)
			continue;
		job->x = -1;
		if (!find_job(cafe, &x, &y))
			continue;
		start_work(cafe, &cafe->floor[y][x]);
		job->x = (int8_t)x;
		job->y = (int8_t)y;
	}
}

/* -- Money and days ----------------------------------------------------------------------- */

static void use_power(struct cafe *cafe)
{
	int64_t watts = LIGHTS_WATTS * (cafe->venue + 1);

	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			const struct machine *machine = &cafe->floor[y][x];
			const struct item_info *info = &item_infos[machine->item];

			if (!is_machine(machine->item))
				watts += info->busy_watts;
			else if (machine->state == MACHINE_BUSY)
				watts += info->busy_watts;
			else if (machine->state != MACHINE_BROKEN)
				watts += info->idle_watts;
		}
	}
	cafe->power_watt_minutes += watts;
}

static void pay(struct cafe *cafe, int64_t *line, int64_t cents)
{
	*line += cents;
	cafe->cash_cents -= cents;
}

static void decide_outcome(struct cafe *cafe)
{
	if (cafe->cash_cents < OVERDRAFT_LIMIT_CENTS)
		cafe->outcome = OUTCOME_BANKRUPT;
	else if (cafe->venue == VENUES - 1 && cafe->cash_cents >= GOAL_CENTS)
		cafe->outcome = OUTCOME_WON;
	else if (cafe->day >= LAST_DAY)
		cafe->outcome = OUTCOME_OUT_OF_TIME;
}

static void close_for_the_night(struct cafe *cafe)
{
	int64_t price_per_kwh = POWER_CENTS_PER_KWH * (cafe->event == EVENT_POWER_PRICES ? 2 : 1);

	for (int i = 0; i < MAX_CUSTOMERS; i++) {
		if (cafe->customers[i].state == CUSTOMER_PLAYING)
			leave(cafe, i);
		cafe->customers[i].state = CUSTOMER_GONE;
	}
	pay(cafe, &cafe->today.rent_cents, venue_infos[cafe->venue].rent_cents);
	pay(cafe, &cafe->today.power_cents, cafe->power_watt_minutes * price_per_kwh / 60000);
	pay(cafe, &cafe->today.wage_cents, (int64_t)cafe->technicians * TECHNICIAN_WAGE_CENTS);
	if (cafe->cash_cents < 0)
		pay(cafe, &cafe->today.interest_cents, -cafe->cash_cents * INTEREST_PERCENT / 100);
	cafe->power_watt_minutes = 0;
	cafe->last_day = cafe->today;
	cafe->day_over = true;
	decide_outcome(cafe);
}

void cafe_tick(struct cafe *cafe)
{
	if (cafe->day_over || cafe->outcome != OUTCOME_PLAYING)
		return;
	update_customers(cafe);
	update_machines(cafe);
	update_technicians(cafe);
	serve_queue(cafe);
	let_people_in(cafe);
	use_power(cafe);
	if (++cafe->minute >= CLOSING_MINUTE)
		close_for_the_night(cafe);
}

static void start_event(struct cafe *cafe)
{
	struct text note;

	cafe->event_days_left -= cafe->event_days_left > 0;
	if (cafe->event_days_left == 0)
		cafe->event = EVENT_NONE;
	if (cafe->event != EVENT_NONE || cafe->day < FIRST_EVENT_DAY ||
	    (int32_t)random_below(&cafe->random, 100) >= EVENT_CHANCE_PERCENT)
		return;
	cafe->event = (enum event)random_between(&cafe->random, 1, EVENTS - 1);
	cafe->event_days_left = random_between(&cafe->random, 1, 3);
	text_clear(&note);
	text_add(&note, event_names[cafe->event]);
	text_add(&note, "! ");
	text_add(&note, event_abouts[cafe->event]);
	add_note(cafe, note.chars);
}

void cafe_next_day(struct cafe *cafe)
{
	static const struct day_report empty;

	if (!cafe->day_over || cafe->outcome != OUTCOME_PLAYING)
		return;
	cafe->day++;
	cafe->minute = OPENING_MINUTE;
	cafe->day_over = false;
	cafe->today = empty;
	start_event(cafe);
}

/* -- What the player does ------------------------------------------------------------------- */

static enum result check_open(const struct cafe *cafe)
{
	return cafe->outcome == OUTCOME_PLAYING ? RESULT_DONE : RESULT_CLOSED;
}

enum result cafe_buy(struct cafe *cafe, int x, int y, enum item item)
{
	struct machine *machine;

	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (!inside(cafe, x, y) || cafe_is_entrance(cafe, x, y) || item <= ITEM_NONE || item >= ITEM_KINDS)
		return RESULT_OUTSIDE;
	machine = &cafe->floor[y][x];
	if (machine->item != ITEM_NONE)
		return RESULT_TILE_TAKEN;
	if (cafe->cash_cents < item_infos[item].price_cents)
		return RESULT_NO_MONEY;
	cafe->cash_cents -= item_infos[item].price_cents;
	machine->item = (uint8_t)item;
	machine->state = MACHINE_IDLE;
	machine->condition = CONDITION_FULL;
	machine->customer = -1;
	return RESULT_DONE;
}

/* The machine at a tile, if the player may change it now. */
static enum result check_item(const struct cafe *cafe, int x, int y)
{
	const struct machine *machine;

	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (!inside(cafe, x, y))
		return RESULT_OUTSIDE;
	machine = &cafe->floor[y][x];
	if (machine->item == ITEM_NONE)
		return RESULT_NOTHING_THERE;
	if (machine->state == MACHINE_BUSY || machine->state == MACHINE_SERVICING)
		return RESULT_IN_USE;
	return RESULT_DONE;
}

enum result cafe_sell(struct cafe *cafe, int x, int y)
{
	enum result result = check_item(cafe, x, y);
	struct machine *machine = &cafe->floor[y][x];

	if (result != RESULT_DONE)
		return result;
	cafe->cash_cents += cafe_resale_cents(machine->item);
	machine->item = ITEM_NONE;
	machine->state = MACHINE_IDLE;
	return RESULT_DONE;
}

enum result cafe_upgrade(struct cafe *cafe, int x, int y)
{
	enum result result = check_item(cafe, x, y);
	struct machine *machine = &cafe->floor[y][x];
	int64_t cost;

	if (result != RESULT_DONE)
		return result;
	cost = cafe_upgrade_cents(machine->item);
	if (!cost)
		return RESULT_NOT_NEEDED;
	if (cafe->cash_cents < cost)
		return RESULT_NO_MONEY;
	cafe->cash_cents -= cost;
	machine->item++;
	machine->state = MACHINE_IDLE;
	machine->condition = CONDITION_FULL;
	return RESULT_DONE;
}

enum result cafe_repair(struct cafe *cafe, int x, int y)
{
	enum result result = check_item(cafe, x, y);
	struct machine *machine = &cafe->floor[y][x];

	if (result != RESULT_DONE)
		return result;
	if (!is_machine(machine->item) ||
	    (machine->state != MACHINE_BROKEN && machine->condition >= SERVICE_BELOW))
		return RESULT_NOT_NEEDED;
	if (cafe->cash_cents < cafe_repair_cents(machine))
		return RESULT_NO_MONEY;
	start_work(cafe, machine);
	return RESULT_DONE;
}

enum result cafe_set_price(struct cafe *cafe, enum tier tier, int32_t cents)
{
	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (tier >= TIERS || cents < MIN_PRICE_CENTS || cents > MAX_PRICE_CENTS)
		return RESULT_LIMIT;
	cafe->prices_cents[tier] = cents;
	return RESULT_DONE;
}

enum result cafe_hire(struct cafe *cafe)
{
	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (cafe->technicians >= MAX_TECHNICIANS)
		return RESULT_LIMIT;
	cafe->jobs[cafe->technicians].x = -1;
	cafe->technicians++;
	return RESULT_DONE;
}

enum result cafe_dismiss(struct cafe *cafe)
{
	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (cafe->technicians == 0)
		return RESULT_LIMIT;
	cafe->technicians--;
	cafe->jobs[cafe->technicians].x = -1;
	return RESULT_DONE;
}

enum result cafe_expand(struct cafe *cafe)
{
	if (check_open(cafe) != RESULT_DONE)
		return RESULT_CLOSED;
	if (cafe->venue == VENUES - 1)
		return RESULT_LIMIT;
	if (cafe->cash_cents < venue_infos[cafe->venue + 1].cost_cents)
		return RESULT_NO_MONEY;
	cafe->cash_cents -= venue_infos[cafe->venue + 1].cost_cents;
	cafe->venue++;
	return RESULT_DONE;
}
