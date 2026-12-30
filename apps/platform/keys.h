/* Turns what UEFI firmware reports about the keyboard into the presses and releases of
 * platform.h. It knows nothing about UEFI calls, so that the tests can run it on any computer. */

#ifndef BOOT_ANYTHING_KEYS_H
#define BOOT_ANYTHING_KEYS_H

#include "platform.h"

/* Most keyboards repeat a held key after 250 to 1000 ms, typically 500 ms. Until the first repeat a
 * key counts as held for this long. */
#define KEYS_FIRST_REPEAT_MS 600
/* After that, a key counts as released when its repeats stop for 2.5 times their interval, within
 * these limits. */
#define KEYS_REPEAT_MIN_MS 100
#define KEYS_REPEAT_MAX_MS 300
#define KEYS_QUEUE_LENGTH 64

enum keys_modifier {
	KEYS_SHIFT = 1,
	KEYS_CTRL = 2,
	KEYS_ALT = 4,
};

enum keys_modifier_source {
	/* The firmware reported the modifiers with a keystroke: they count as held while that
	 * keystroke repeats. */
	KEYS_WITH_KEYSTROKE,
	/* The firmware reported the modifiers as they are right now, which includes releases. */
	KEYS_CURRENT,
};

struct keys_held {
	bool is_down;
	bool is_exact; /* Released by the firmware's report, not by a timeout. */
	uint64_t last_ms;
	uint64_t timeout_ms;
};

struct keys {
	struct keys_held held[KEY_COUNT];
	struct platform_event queue[KEYS_QUEUE_LENGTH];
	unsigned int queue_start;
	unsigned int queue_length;
};

/* The key for a UEFI keystroke, or KEY_NONE for keys that platform.h does not name. */
enum platform_key keys_from_firmware(uint16_t scan_code, uint16_t character);

/* A keystroke: a press, or a repeat of a key that is held. */
void keys_stroke(struct keys *keys, enum platform_key key, uint64_t now_ms);

/* Shift, Ctrl and Alt as the firmware reports them; `held` is a set of keys_modifier. */
void keys_modifiers(struct keys *keys, unsigned int held, enum keys_modifier_source source, uint64_t now_ms);

bool keys_next(struct keys *keys, uint64_t now_ms, struct platform_event *event);

#endif /* BOOT_ANYTHING_KEYS_H */
