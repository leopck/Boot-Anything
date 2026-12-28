/* The keyboard, through the firmware's text input. keys.c makes up the releases. */

#include "efi_platform.h"
#include "keys.h"

static const EFI_GUID INPUT_EX_GUID = EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL_GUID;

static EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL *input_ex;
static struct keys *keys;

void efi_input_open(void)
{
	keys = platform_allocate(sizeof(*keys));
	void *protocol;
	if (efi_boot->handle_protocol(efi_system->console_in_handle, &INPUT_EX_GUID, &protocol) == EFI_SUCCESS)
		input_ex = protocol;
	if (input_ex) {
		/* Ask for Shift, Ctrl and Alt on their own as well; firmware that cannot ignores it. */
		uint8_t toggles = EFI_TOGGLE_STATE_VALID | EFI_KEY_STATE_EXPOSED;
		input_ex->set_state(input_ex, &toggles);
		input_ex->reset(input_ex, false);
	} else {
		efi_system->con_in->reset(efi_system->con_in, false);
	}
}

static unsigned int modifiers(uint32_t shift_state)
{
	unsigned int held = 0;
	if (shift_state & (EFI_LEFT_SHIFT_PRESSED | EFI_RIGHT_SHIFT_PRESSED))
		held |= KEYS_SHIFT;
	if (shift_state & (EFI_LEFT_CONTROL_PRESSED | EFI_RIGHT_CONTROL_PRESSED))
		held |= KEYS_CTRL;
	if (shift_state & (EFI_LEFT_ALT_PRESSED | EFI_RIGHT_ALT_PRESSED))
		held |= KEYS_ALT;
	return held;
}

/* Returns false when no keystroke is waiting. */
static bool read_extended(uint64_t now_ms)
{
	EFI_KEY_DATA data = { 0 };
	EFI_STATUS status = input_ex->read_key_stroke_ex(input_ex, &data);
	uint32_t shift_state = data.key_state.key_shift_state;
	bool has_shift_state = shift_state & EFI_SHIFT_STATE_VALID;
	if (status == EFI_NOT_READY) {
		/* The specification lets firmware report the modifiers held now, even without a keystroke. */
		if (has_shift_state)
			keys_modifiers(keys, modifiers(shift_state), KEYS_CURRENT, now_ms);
		return false;
	}
	if (status != EFI_SUCCESS)
		return false;
	if (has_shift_state)
		keys_modifiers(keys, modifiers(shift_state), KEYS_WITH_KEYSTROKE, now_ms);
	keys_stroke(keys, keys_from_firmware(data.key.scan_code, data.key.unicode_char), now_ms);
	return true;
}

static bool read_simple(uint64_t now_ms)
{
	EFI_INPUT_KEY key;
	if (efi_system->con_in->read_key_stroke(efi_system->con_in, &key) != EFI_SUCCESS)
		return false;
	keys_stroke(keys, keys_from_firmware(key.scan_code, key.unicode_char), now_ms);
	return true;
}

bool platform_next_event(struct platform_event *event)
{
	uint64_t now_ms = platform_milliseconds();
	/* Bounded, in case firmware keeps reporting something. */
	for (unsigned int i = 0; i < KEYS_QUEUE_LENGTH / 4; i++) {
		if (!(input_ex ? read_extended(now_ms) : read_simple(now_ms)))
			break;
	}
	return keys_next(keys, now_ms, event);
}
