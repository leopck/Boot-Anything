/* Which keys are down, from the platform's presses and releases.
 *
 * Firmware usually repeats only the key pressed last, and the platform reports a release only
 * once the repeats stop (see platform_next_event), so a "held" key may lag behind the real key
 * by a fraction of a second. Games built on this never need more than two keys at once.
 */

#ifndef COMMON_INPUT_H
#define COMMON_INPUT_H

#include <stdbool.h>
#include <stdint.h>

#include "platform.h"

#define INPUT_MAX_PRESSES 16

struct input {
	bool held[KEY_COUNT];
	/* The key has been repeated since it went down, so it is certainly being held. */
	bool repeated[KEY_COUNT];
	uint64_t down_since[KEY_COUNT];
	/* Presses since the last update, repeats included, oldest first. */
	enum platform_key presses[INPUT_MAX_PRESSES];
	unsigned int press_count;
};

/* Read every waiting event. `now` is platform_milliseconds(). */
void input_update(struct input *input, uint64_t now);
bool input_was_pressed(const struct input *input, enum platform_key key);
/* Forget everything held, for example when a new screen starts. */
void input_reset(struct input *input);

#endif /* COMMON_INPUT_H */
