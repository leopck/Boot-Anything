#include "keys.h"

/* UEFI scan codes */
enum {
	SCAN_UP = 0x01,
	SCAN_DOWN = 0x02,
	SCAN_RIGHT = 0x03,
	SCAN_LEFT = 0x04,
	SCAN_F1 = 0x0b,
	SCAN_F10 = 0x14,
	SCAN_F11 = 0x15,
	SCAN_F12 = 0x16,
	SCAN_ESCAPE = 0x17,
};

/* A key is the same key with or without Shift, so that its release matches its press. UEFI only
 * reports characters, so this assumes a US layout. */
static const char SHIFTED[] = "!@#$%^&*()_+{}|:\"<>?~";
static const char UNSHIFTED[] = "1234567890-=[]\\;',./`";

static enum platform_key from_character(uint16_t character)
{
	switch (character) {
	case 8:
		return KEY_BACKSPACE;
	case 9:
		return KEY_TAB;
	case 10:
	case 13:
		return KEY_ENTER;
	case 27:
		return KEY_ESCAPE;
	}
	/* Some firmware reports Ctrl with a letter as the old control character. */
	if (character >= 1 && character <= 26)
		return (enum platform_key)('a' + character - 1);
	if (character >= 'A' && character <= 'Z')
		return (enum platform_key)(character - 'A' + 'a');
	for (unsigned int i = 0; SHIFTED[i]; i++) {
		if (character == (uint16_t)SHIFTED[i])
			return (enum platform_key)UNSHIFTED[i];
	}
	if (character >= ' ' && character < 127)
		return (enum platform_key)character;
	return KEY_NONE;
}

enum platform_key keys_from_firmware(uint16_t scan_code, uint16_t character)
{
	switch (scan_code) {
	case 0:
		return from_character(character);
	case SCAN_UP:
		return KEY_UP;
	case SCAN_DOWN:
		return KEY_DOWN;
	case SCAN_LEFT:
		return KEY_LEFT;
	case SCAN_RIGHT:
		return KEY_RIGHT;
	case SCAN_F11:
		return (enum platform_key)(KEY_F1 + 10);
	case SCAN_F12:
		return (enum platform_key)(KEY_F1 + 11);
	case SCAN_ESCAPE:
		return KEY_ESCAPE;
	}
	if (scan_code >= SCAN_F1 && scan_code <= SCAN_F10)
		return (enum platform_key)(KEY_F1 + scan_code - SCAN_F1);
	return KEY_NONE;
}

static bool queue(struct keys *keys, enum platform_key key, bool pressed)
{
	if (keys->queue_length == KEYS_QUEUE_LENGTH)
		return false;
	unsigned int end = (keys->queue_start + keys->queue_length++) % KEYS_QUEUE_LENGTH;
	keys->queue[end] = (struct platform_event){ .key = key, .pressed = pressed };
	return true;
}

static uint64_t repeat_timeout(uint64_t interval_ms)
{
	uint64_t timeout = interval_ms * 5 / 2;
	if (timeout < KEYS_REPEAT_MIN_MS)
		return KEYS_REPEAT_MIN_MS;
	return timeout > KEYS_REPEAT_MAX_MS ? KEYS_REPEAT_MAX_MS : timeout;
}

/* A dropped press leaves the key up, so presses and releases always pair. */
static void press(struct keys *keys, enum platform_key key, bool is_exact, uint64_t now_ms)
{
	struct keys_held *held = &keys->held[key];
	if (!queue(keys, key, true))
		return;
	held->timeout_ms = held->is_down ? repeat_timeout(now_ms - held->last_ms) : KEYS_FIRST_REPEAT_MS;
	held->is_down = true;
	held->is_exact = is_exact;
	held->last_ms = now_ms;
}

static void release(struct keys *keys, enum platform_key key)
{
	if (keys->held[key].is_down && queue(keys, key, false))
		keys->held[key].is_down = false;
}

void keys_stroke(struct keys *keys, enum platform_key key, uint64_t now_ms)
{
	if (key > KEY_NONE && key < KEY_COUNT)
		press(keys, key, false, now_ms);
}

static const struct {
	enum keys_modifier modifier;
	enum platform_key key;
} MODIFIERS[] = {
	{ KEYS_SHIFT, KEY_SHIFT },
	{ KEYS_CTRL, KEY_CTRL },
	{ KEYS_ALT, KEY_ALT },
};

void keys_modifiers(struct keys *keys, unsigned int held, enum keys_modifier_source source, uint64_t now_ms)
{
	for (unsigned int i = 0; i < sizeof(MODIFIERS) / sizeof(MODIFIERS[0]); i++) {
		enum platform_key key = MODIFIERS[i].key;
		struct keys_held *state = &keys->held[key];
		if (!(held & MODIFIERS[i].modifier))
			release(keys, key);
		else if (state->is_down && state->is_exact)
			continue;
		else if (source == KEYS_WITH_KEYSTROKE)
			press(keys, key, false, now_ms);
		else if (state->is_down)
			state->is_exact = true;
		else
			press(keys, key, true, now_ms);
	}
}

static void release_expired(struct keys *keys, uint64_t now_ms)
{
	for (unsigned int key = 0; key < KEY_COUNT; key++) {
		struct keys_held *held = &keys->held[key];
		if (held->is_down && !held->is_exact && now_ms - held->last_ms >= held->timeout_ms)
			release(keys, (enum platform_key)key);
	}
}

bool keys_next(struct keys *keys, uint64_t now_ms, struct platform_event *event)
{
	if (keys->queue_length == 0)
		release_expired(keys, now_ms);
	if (keys->queue_length == 0)
		return false;
	*event = keys->queue[keys->queue_start];
	keys->queue_start = (keys->queue_start + 1) % KEYS_QUEUE_LENGTH;
	keys->queue_length--;
	return true;
}
