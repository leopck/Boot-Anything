/* Plays LAN Lounge's simulation (apps/tycoon/cafe.c) with fixed ways of running the cafe, to
 * check its economy from tests/test_games.py. Built with apps/host/host.c's memory functions.
 *
 *   cafe_strategies STRATEGY SEED
 *
 * Prints "outcome OUTCOME day DAY cash DOLLARS served N most_cash DOLLARS". Strategies:
 *   idle      changes nothing
 *   sensible  grows steadily: keeps machines working, buys when it can, moves to bigger venues
 *   reckless  spends everything at once on the dearest things and charges the highest prices
 *   flipper   buys and sells the same machine over and over, looking for free money
 *   greedy    builds like `sensible` but then charges the highest prices
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cafe.h"

#define RESERVE_CENTS (200 * 100)

typedef void (*strategy)(struct cafe *cafe);

static void idle(struct cafe *cafe)
{
	(void)cafe;
}

static bool first_free_tile(const struct cafe *cafe, int *x, int *y)
{
	for (int row = 0; row < cafe_depth(cafe); row++) {
		for (int column = 0; column < cafe_width(cafe); column++) {
			if (!cafe_is_entrance(cafe, column, row) && cafe->floor[row][column].item == ITEM_NONE) {
				*x = column;
				*y = row;
				return true;
			}
		}
	}
	return false;
}

static int free_tiles(const struct cafe *cafe)
{
	int count = 0;

	for (int row = 0; row < cafe_depth(cafe); row++) {
		for (int column = 0; column < cafe_width(cafe); column++)
			count += !cafe_is_entrance(cafe, column, row) && cafe->floor[row][column].item == ITEM_NONE;
	}
	return count;
}

static int machines(const struct cafe *cafe)
{
	return cafe_count_items(cafe, ITEM_OFFICE_PC) + cafe_count_items(cafe, ITEM_GAMING_PC) +
	       cafe_count_items(cafe, ITEM_PRO_PC);
}

static bool buy_somewhere(struct cafe *cafe, enum item item)
{
	int x;
	int y;

	if (cafe->cash_cents < item_infos[item].price_cents + RESERVE_CENTS || !first_free_tile(cafe, &x, &y))
		return false;
	return cafe_buy(cafe, x, y, item) == RESULT_DONE;
}

static void look_after_machines(struct cafe *cafe)
{
	for (int y = 0; y < cafe_depth(cafe); y++) {
		for (int x = 0; x < cafe_width(cafe); x++) {
			const struct machine *machine = &cafe->floor[y][x];

			if (machine->state == MACHINE_BROKEN || (!cafe->technicians && machine->condition < 600))
				cafe_repair(cafe, x, y);
		}
	}
}

/* What a sensible owner buys next, for a mix of about 4 office, 4 gaming and 2 pro machines in
 * every 10, with air conditioning, a snack bar and a few plants. */
static enum item next_purchase(const struct cafe *cafe)
{
	int count = machines(cafe);
	int gaming = cafe_count_items(cafe, ITEM_GAMING_PC);
	int pro = cafe_count_items(cafe, ITEM_PRO_PC);

	if (count >= 6 && cafe_count_items(cafe, ITEM_AIR_CONDITIONER) < count / 10 + 1)
		return ITEM_AIR_CONDITIONER;
	if (count >= 8 && !cafe_count_items(cafe, ITEM_SNACK_BAR))
		return ITEM_SNACK_BAR;
	if (count >= 10 && cafe_count_items(cafe, ITEM_SOFA) < 1)
		return ITEM_SOFA;
	if (count >= 12 && cafe_count_items(cafe, ITEM_PLANT) < count / 8)
		return ITEM_PLANT;
	if (cafe->venue >= 1 && pro * 10 < count * 2)
		return ITEM_PRO_PC;
	if (count >= 5 && gaming * 10 < count * 4)
		return ITEM_GAMING_PC;
	return ITEM_OFFICE_PC;
}

static void grow(struct cafe *cafe)
{
	int count = machines(cafe);

	if (count >= 10 * (cafe->technicians + 1) && cafe->technicians < MAX_TECHNICIANS)
		cafe_hire(cafe);
	if (cafe->venue < VENUES - 1 && free_tiles(cafe) <= 2 &&
	    cafe->cash_cents >= venue_infos[cafe->venue + 1].cost_cents + RESERVE_CENTS)
		cafe_expand(cafe);
	while (free_tiles(cafe) > 0 && buy_somewhere(cafe, next_purchase(cafe)))
		continue;
}

static void sensible(struct cafe *cafe)
{
	look_after_machines(cafe);
	if (cafe->minute % 60 == 0)
		grow(cafe);
}

static void reckless(struct cafe *cafe)
{
	if (cafe->day == 1 && cafe->minute == OPENING_MINUTE) {
		while (cafe_hire(cafe) == RESULT_DONE)
			continue;
		cafe_expand(cafe);
		for (int tier = 0; tier < TIERS; tier++)
			cafe_set_price(cafe, (enum tier)tier, MAX_PRICE_CENTS);
	}
	while (free_tiles(cafe) && cafe->cash_cents >= item_infos[ITEM_PRO_PC].price_cents) {
		int x;
		int y;

		first_free_tile(cafe, &x, &y);
		cafe_buy(cafe, x, y, ITEM_PRO_PC);
	}
}

static void flipper(struct cafe *cafe)
{
	for (int i = 0; i < 20; i++) {
		if (cafe_buy(cafe, 5, 4, ITEM_PRO_PC) == RESULT_DONE)
			cafe_sell(cafe, 5, 4);
		if (cafe_buy(cafe, 5, 4, ITEM_OFFICE_PC) == RESULT_DONE)
			cafe_upgrade(cafe, 5, 4);
		cafe_sell(cafe, 5, 4);
	}
}

static void greedy(struct cafe *cafe)
{
	if (cafe->day < 20) {
		sensible(cafe);
		return;
	}
	look_after_machines(cafe);
	for (int tier = 0; tier < TIERS; tier++)
		cafe_set_price(cafe, (enum tier)tier, MAX_PRICE_CENTS);
}

static strategy find_strategy(const char *name)
{
	static const struct {
		const char *name;
		strategy play;
	} strategies[] = {
		{ "idle", idle }, { "sensible", sensible }, { "reckless", reckless },
		{ "flipper", flipper }, { "greedy", greedy },
	};

	for (size_t i = 0; i < sizeof(strategies) / sizeof(strategies[0]); i++) {
		if (strcmp(name, strategies[i].name) == 0)
			return strategies[i].play;
	}
	fprintf(stderr, "unknown strategy %s\n", name);
	exit(2);
}

int main(int argc, char **argv)
{
	static const char *const outcomes[] = { "playing", "won", "bankrupt", "out_of_time" };
	static struct cafe cafe;
	strategy play;
	int64_t most_cash = 0;
	bool verbose = argc > 3;

	if (argc < 3) {
		fprintf(stderr, "usage: cafe_strategies STRATEGY SEED [verbose]\n");
		return 2;
	}
	play = find_strategy(argv[1]);
	cafe_new(&cafe, (uint32_t)strtoul(argv[2], NULL, 10));
	while (cafe.outcome == OUTCOME_PLAYING) {
		play(&cafe);
		cafe_tick(&cafe);
		most_cash = cafe.cash_cents > most_cash ? cafe.cash_cents : most_cash;
		if (!cafe.day_over)
			continue;
		if (verbose)
			printf("day %d venue %d cash %lld rep %d machines %d techs %d served %d away %d "
			       "breakdowns %d play %lld power %lld parts %lld prices %d/%d/%d\n",
			       cafe.day, cafe.venue, (long long)cafe.cash_cents / 100, cafe.reputation,
			       machines(&cafe), cafe.technicians, cafe.last_day.served, cafe.last_day.turned_away,
			       cafe.last_day.breakdowns, (long long)cafe.last_day.play_cents / 100,
			       (long long)cafe.last_day.power_cents / 100, (long long)cafe.last_day.parts_cents / 100, cafe.prices_cents[0],
			       cafe.prices_cents[1], cafe.prices_cents[2]);
		cafe_next_day(&cafe);
	}
	printf("outcome %s day %d cash %lld served %lld most_cash %lld\n", outcomes[cafe.outcome], cafe.day,
	       (long long)cafe.cash_cents / 100, (long long)cafe.total_served, (long long)most_cash / 100);
	return 0;
}
