#include "input.h"

void input_update(struct input *input, uint64_t now)
{
	struct platform_event event;

	input->press_count = 0;
	while (platform_next_event(&event)) {
		unsigned int key = (unsigned int)event.key;

		if (key >= KEY_COUNT)
			continue;
		if (!event.pressed) {
			input->held[key] = false;
			input->repeated[key] = false;
			continue;
		}
		if (input->held[key]) {
			input->repeated[key] = true;
		} else {
			input->held[key] = true;
			input->down_since[key] = now;
		}
		if (input->press_count < INPUT_MAX_PRESSES)
			input->presses[input->press_count++] = event.key;
	}
}

bool input_was_pressed(const struct input *input, enum platform_key key)
{
	for (unsigned int i = 0; i < input->press_count; i++) {
		if (input->presses[i] == key)
			return true;
	}
	return false;
}

void input_reset(struct input *input)
{
	for (unsigned int key = 0; key < KEY_COUNT; key++) {
		input->held[key] = false;
		input->repeated[key] = false;
	}
	input->press_count = 0;
}
