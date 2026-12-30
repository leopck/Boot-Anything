/* What a game or app gets from the computer's firmware. There is no operating system and no C library.
 *
 * An app implements app_main() and links with the platform, which is the only code that talks to
 * UEFI. The same app can be built for a normal computer with another implementation, for tests.
 */

#ifndef BOOT_ANYTHING_PLATFORM_H
#define BOOT_ANYTHING_PLATFORM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* The picture. The app draws 0x00RRGGBB pixels at a size of its choice. The platform scales it by
 * whole numbers to the largest size that fits, and centres it. */
struct platform_screen {
	uint32_t *pixels;
	unsigned int width;
	unsigned int height;
};

/* Call once, before anything else. Returns false if the computer has no usable screen. */
bool platform_open_screen(struct platform_screen *screen, unsigned int width, unsigned int height);

/* Show what was drawn. */
void platform_present(void);

/* Keys: printable characters are their ASCII code in lower case. */
enum platform_key {
	KEY_NONE = 0,
	KEY_BACKSPACE = 8,
	KEY_TAB = 9,
	KEY_ENTER = 13,
	KEY_ESCAPE = 27,
	KEY_UP = 256,
	KEY_DOWN,
	KEY_LEFT,
	KEY_RIGHT,
	KEY_SHIFT,
	KEY_CTRL,
	KEY_ALT,
	KEY_F1 = 288, /* F2 to F12 follow. */
	KEY_COUNT = 320,
};

struct platform_event {
	enum platform_key key;
	bool pressed;
};

/* The next key that was pressed or released. Returns false when there is none.
 *
 * Most firmware reports only presses, repeated while a key is held. The platform then reports the
 * release once the repeats stop, so an app can always rely on both. */
bool platform_next_event(struct platform_event *event);

/* Time since the app started. */
uint64_t platform_milliseconds(void);
void platform_sleep(unsigned int milliseconds);

/* Memory. platform_allocate() returns zeroed memory, or stops the app with a message. */
void *platform_allocate(size_t size);
void platform_free(void *memory);

/* A file that came along with the app, such as "doom1.wad". Returns NULL if it is not there. */
const uint8_t *platform_file(const char *name, size_t *size);

/* The names of all files that came along with the app, sorted, for apps that let people choose
 * one. Sets *count. The list stays valid until the app ends. */
const char *const *platform_list_files(size_t *count);

/* Show a message as text and return to the boot menu after a key. */
void platform_fail(const char *message) __attribute__((noreturn));

/* The app. It returns to the boot menu when this returns. */
void app_main(void);

#endif /* BOOT_ANYTHING_PLATFORM_H */
