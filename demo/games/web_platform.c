/* apps/platform/platform.h for a web browser, so that the demo can run Boot-Anything's own games.
 *
 * demo/site/game.js supplies the imports below. A game's main loop never returns to the browser, so
 * the build runs Binaryen's Asyncify over the program: web_sleep() and web_present() may then pause
 * the game, let the browser draw and read keys, and carry on where it stopped.
 */

#include "platform.h"

#define IMPORT(name) __attribute__((import_module("env"), import_name(name)))
#define EXPORT(name) __attribute__((export_name(name)))

#define PAGE_BYTES 65536
#define ALIGNMENT 16
#define ASYNCIFY_BYTES 65536

IMPORT("present") void web_present(const uint32_t *pixels, unsigned int width, unsigned int height);
/* The next key event as key | pressed << 16, or -1 when there is none. */
IMPORT("next_event") int web_next_event(void);
IMPORT("milliseconds") double web_milliseconds(void);
IMPORT("sleep") void web_sleep(unsigned int milliseconds);
IMPORT("fail") void web_fail(const char *message) __attribute__((noreturn));

extern unsigned char __heap_base;

/* A freed block keeps its size in front of it and waits in this list for an allocation that fits. */
struct block {
	size_t size;
	struct block *next;
};

static struct block *free_blocks;
static uintptr_t heap_end;
static struct platform_screen screen;
/* Where Asyncify keeps the paused game's call stack: two pointers, then the space itself. */
static uint32_t asyncify_area[ASYNCIFY_BYTES / sizeof(uint32_t)];

EXPORT("asyncify_area") uint32_t *asyncify_area_address(void)
{
	asyncify_area[0] = (uint32_t)(uintptr_t)&asyncify_area[2];
	asyncify_area[1] = (uint32_t)(uintptr_t)&asyncify_area[ASYNCIFY_BYTES / sizeof(uint32_t)];
	return asyncify_area;
}

/* The build turns on bulk memory, so these become single instructions instead of calling themselves. */
void *memset(void *destination, int value, size_t length)
{
	return __builtin_memset(destination, value, length);
}

void *memcpy(void *destination, const void *source, size_t length)
{
	return __builtin_memmove(destination, source, length);
}

void *memmove(void *destination, const void *source, size_t length)
{
	return __builtin_memmove(destination, source, length);
}

static uintptr_t grow_heap(size_t size)
{
	uintptr_t start;
	size_t total;

	if (!heap_end)
		heap_end = ((uintptr_t)&__heap_base + ALIGNMENT - 1) & ~(uintptr_t)(ALIGNMENT - 1);
	start = heap_end;
	heap_end += size;
	total = __builtin_wasm_memory_size(0) * PAGE_BYTES;
	if (heap_end > total &&
	    __builtin_wasm_memory_grow(0, (heap_end - total + PAGE_BYTES - 1) / PAGE_BYTES) == (size_t)-1)
		platform_fail("The browser gave the game no more memory.");
	return start;
}

void *platform_allocate(size_t size)
{
	struct block **link;
	struct block *found;

	size = (size + sizeof(struct block) + ALIGNMENT - 1) & ~(size_t)(ALIGNMENT - 1);
	for (link = &free_blocks; *link; link = &(*link)->next) {
		if ((*link)->size >= size) {
			found = *link;
			*link = found->next;
			return memset(found + 1, 0, found->size - sizeof(struct block));
		}
	}
	found = (struct block *)grow_heap(size);
	found->size = size;
	return memset(found + 1, 0, size - sizeof(struct block));
}

void platform_free(void *memory)
{
	struct block *freed;

	if (!memory)
		return;
	freed = (struct block *)memory - 1;
	freed->next = free_blocks;
	free_blocks = freed;
}

bool platform_open_screen(struct platform_screen *out, unsigned int width, unsigned int height)
{
	screen.width = width;
	screen.height = height;
	screen.pixels = platform_allocate((size_t)width * height * sizeof(uint32_t));
	*out = screen;
	return true;
}

void platform_present(void)
{
	web_present(screen.pixels, screen.width, screen.height);
}

bool platform_next_event(struct platform_event *event)
{
	int next = web_next_event();

	if (next < 0)
		return false;
	event->key = (enum platform_key)(next & 0xffff);
	event->pressed = (next >> 16) != 0;
	return true;
}

uint64_t platform_milliseconds(void)
{
	return (uint64_t)web_milliseconds();
}

void platform_sleep(unsigned int milliseconds)
{
	web_sleep(milliseconds);
}

const uint8_t *platform_file(const char *name, size_t *size)
{
	*size = 0;
	return NULL;
}

const char *const *platform_list_files(size_t *count)
{
	*count = 0;
	return NULL;
}

void platform_fail(const char *message)
{
	web_fail(message);
}

EXPORT("run") void run(void)
{
	app_main();
}
