/* A small deterministic random number generator (xorshift32), the same on every computer. */

#ifndef COMMON_RANDOM_H
#define COMMON_RANDOM_H

#include <stdint.h>

struct random {
	uint32_t state;
};

static inline void random_seed(struct random *random, uint32_t seed)
{
	/* Zero would stay zero forever. */
	random->state = seed ? seed : 0x9e3779b9u;
}

static inline uint32_t random_next(struct random *random)
{
	uint32_t x = random->state;

	x ^= x << 13;
	x ^= x >> 17;
	x ^= x << 5;
	random->state = x;
	return x;
}

/* 0 to limit - 1. */
static inline uint32_t random_below(struct random *random, uint32_t limit)
{
	return (uint32_t)(((uint64_t)random_next(random) * limit) >> 32);
}

/* low to high, both included. */
static inline int32_t random_between(struct random *random, int32_t low, int32_t high)
{
	return low + (int32_t)random_below(random, (uint32_t)(high - low + 1));
}

#endif /* COMMON_RANDOM_H */
