/* platform.h for a normal computer, without a screen or a keyboard, for tests and screenshots.
 *
 * A script of key presses drives the app, and a pretend clock moves on by a fixed step at every
 * picture, so a run gives the same result every time and takes far less than real time.
 *
 *   GAME [--script FILE] [--out DIR] [--frame-ms N] [--max-ms N] [--exact-keys]
 *
 * Script lines (times in milliseconds; # starts a comment):
 *   wait MS            let time pass
 *   press KEY          put a key down
 *   release KEY        lift it
 *   hold KEY MS        press, wait, release
 *   tap KEY            hold for 60 ms
 *   shot NAME          save the next picture as DIR/NAME.ppm
 * KEY is a letter or digit, or one of: enter escape space tab backspace up down left right
 * shift ctrl alt f1..f12.
 *
 * Keys reach the app the way the UEFI platform reports them: the firmware repeats only the key
 * pressed last, 500 ms after it goes down and then every 33 ms, and a release comes once the
 * repeats stop (600 ms after a lone press, 100 ms after a repeat). --exact-keys reports the
 * script's presses and releases as they are instead.
 *
 * Every TRACE() of the app is printed as "trace FACT VALUE TIME". The program prints
 * "returned TIME" and exits with 0 when app_main() returns; it fails if that does not happen
 * within --max-ms.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "platform.h"

#define FIRST_REPEAT_MS 500
#define REPEAT_MS 33
#define RELEASE_AFTER_PRESS_MS 600
#define RELEASE_AFTER_REPEAT_MS 100
#define TAP_MS 60
#define MAX_LINE 256
#define MAX_NAME 64

enum action { ACTION_PRESS, ACTION_RELEASE, ACTION_SHOT };

struct step {
	uint64_t time;
	enum action action;
	enum platform_key key;
	char name[MAX_NAME];
};

struct steps {
	struct step *items;
	size_t count;
	size_t capacity;
};

struct options {
	const char *script;
	const char *out;
	unsigned int frame_ms;
	uint64_t max_ms;
	int exact_keys;
};

static struct options options = { NULL, ".", 16, 600000, 0 };
static struct steps events;       /* key presses and releases the app sees, in time order */
static size_t next_event;
static struct steps shots;        /* pictures to save, in time order */
static size_t next_shot;
static struct platform_screen screen;
static uint64_t clock_ms;

static void stop(const char *message, const char *detail)
{
	fprintf(stderr, "host: %s%s%s\n", message, detail ? ": " : "", detail ? detail : "");
	exit(2);
}

static void add_step(struct steps *steps, struct step step)
{
	if (steps->count == steps->capacity) {
		steps->capacity = steps->capacity ? 2 * steps->capacity : 64;
		steps->items = realloc(steps->items, steps->capacity * sizeof(*steps->items));
		if (!steps->items)
			stop("out of memory", NULL);
	}
	steps->items[steps->count++] = step;
}

static enum platform_key parse_key(const char *name)
{
	static const struct {
		const char *name;
		enum platform_key key;
	} named[] = {
		{ "enter", KEY_ENTER }, { "escape", KEY_ESCAPE }, { "space", ' ' }, { "tab", KEY_TAB },
		{ "backspace", KEY_BACKSPACE }, { "up", KEY_UP }, { "down", KEY_DOWN },
		{ "left", KEY_LEFT }, { "right", KEY_RIGHT }, { "shift", KEY_SHIFT },
		{ "ctrl", KEY_CTRL }, { "alt", KEY_ALT },
	};

	for (size_t i = 0; i < sizeof(named) / sizeof(named[0]); i++) {
		if (strcmp(name, named[i].name) == 0)
			return named[i].key;
	}
	if (name[0] == 'f' && name[1] >= '1' && name[1] <= '9') {
		int number = atoi(name + 1);

		if (number >= 1 && number <= 12)
			return (enum platform_key)(KEY_F1 + number - 1);
	}
	if (strlen(name) == 1 && name[0] > ' ' && name[0] < 127)
		return (enum platform_key)name[0];
	stop("unknown key", name);
	return KEY_NONE;
}

static void add_key(struct steps *steps, uint64_t time, enum action action, const char *key)
{
	struct step step = { time, action, parse_key(key), "" };

	add_step(steps, step);
}

/* The script as presses, releases and shots in the order they happen. */
static struct steps read_script(const char *path)
{
	struct steps steps = { NULL, 0, 0 };
	char line[MAX_LINE];
	uint64_t time = 0;
	FILE *file = fopen(path, "r");

	if (!file)
		stop("cannot open the script", path);
	while (fgets(line, sizeof(line), file)) {
		char word[MAX_NAME] = "";
		char argument[MAX_NAME] = "";
		unsigned long number = 0;
		int fields = sscanf(line, " %63s %63s %lu", word, argument, &number);

		if (fields < 1 || word[0] == '#')
			continue;
		if (strcmp(word, "wait") == 0 && fields >= 2) {
			time += strtoul(argument, NULL, 10);
		} else if (strcmp(word, "press") == 0 && fields >= 2) {
			add_key(&steps, time, ACTION_PRESS, argument);
		} else if (strcmp(word, "release") == 0 && fields >= 2) {
			add_key(&steps, time, ACTION_RELEASE, argument);
		} else if ((strcmp(word, "hold") == 0 && fields == 3) ||
			   (strcmp(word, "tap") == 0 && fields >= 2)) {
			add_key(&steps, time, ACTION_PRESS, argument);
			time += fields == 3 ? number : TAP_MS;
			add_key(&steps, time, ACTION_RELEASE, argument);
		} else if (strcmp(word, "shot") == 0 && fields >= 2) {
			struct step step = { time, ACTION_SHOT, KEY_NONE, "" };

			snprintf(step.name, sizeof(step.name), "%s", argument);
			add_step(&steps, step);
		} else {
			stop("cannot understand this script line", line);
		}
	}
	fclose(file);
	return steps;
}

static int is_modifier(enum platform_key key)
{
	return key == KEY_SHIFT || key == KEY_CTRL || key == KEY_ALT;
}

/* When the key pressed at script step `index` is let go, or another key takes over the
 * repeating, whichever is first. */
static uint64_t repeats_end(const struct steps *script, size_t index)
{
	enum platform_key key = script->items[index].key;

	for (size_t i = index + 1; i < script->count; i++) {
		const struct step *step = &script->items[i];

		if (step->action == ACTION_RELEASE && step->key == key)
			return step->time;
		if (step->action == ACTION_PRESS && !is_modifier(step->key))
			return step->time;
	}
	return UINT64_MAX;
}

static void add_firmware_press(struct steps *out, const struct steps *script, size_t index)
{
	const struct step *press = &script->items[index];
	uint64_t end = repeats_end(script, index);
	uint64_t last = press->time;
	struct step event = *press;

	add_step(out, event);
	for (uint64_t time = press->time + FIRST_REPEAT_MS; time < end; time += REPEAT_MS) {
		event.time = last = time;
		add_step(out, event);
		if (end == UINT64_MAX && time > options.max_ms)
			break;
	}
	event.action = ACTION_RELEASE;
	event.time = last + (last == press->time ? RELEASE_AFTER_PRESS_MS : RELEASE_AFTER_REPEAT_MS);
	add_step(out, event);
}

/* Insertion sort: stable, so steps at the same time keep the script's order. */
static void sort_by_time(struct steps *steps)
{
	for (size_t i = 1; i < steps->count; i++) {
		struct step step = steps->items[i];
		size_t j = i;

		for (; j > 0 && steps->items[j - 1].time > step.time; j--)
			steps->items[j] = steps->items[j - 1];
		steps->items[j] = step;
	}
}

/* The events as the UEFI platform would report them for the script. Shots go to `shots`. */
static struct steps firmware_events(const struct steps *script)
{
	struct steps out = { NULL, 0, 0 };

	for (size_t i = 0; i < script->count; i++) {
		const struct step *step = &script->items[i];

		if (step->action == ACTION_SHOT)
			add_step(&shots, *step);
		else if (is_modifier(step->key) || options.exact_keys)
			add_step(&out, *step);
		else if (step->action == ACTION_PRESS)
			add_firmware_press(&out, script, i);
	}
	sort_by_time(&out);
	return out;
}

static void write_picture(const char *name)
{
	char path[1024];
	FILE *file;

	snprintf(path, sizeof(path), "%s/%s.ppm", options.out, name);
	file = fopen(path, "wb");
	if (!file)
		stop("cannot write", path);
	fprintf(file, "P6\n%u %u\n255\n", screen.width, screen.height);
	for (size_t i = 0; i < (size_t)screen.width * screen.height; i++) {
		uint32_t pixel = screen.pixels[i];
		unsigned char bytes[3] = { (unsigned char)(pixel >> 16), (unsigned char)(pixel >> 8),
					   (unsigned char)pixel };

		fwrite(bytes, 1, 3, file);
	}
	fclose(file);
	printf("shot %s %llu\n", name, (unsigned long long)clock_ms);
}

static void advance_clock(uint64_t milliseconds)
{
	clock_ms += milliseconds;
	if (clock_ms > options.max_ms) {
		fprintf(stderr, "host: the app did not return within %llu ms\n",
			(unsigned long long)options.max_ms);
		exit(3);
	}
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
	while (next_shot < shots.count && shots.items[next_shot].time <= clock_ms)
		write_picture(shots.items[next_shot++].name);
	advance_clock(options.frame_ms);
}

bool platform_next_event(struct platform_event *event)
{
	if (next_event >= events.count || events.items[next_event].time > clock_ms)
		return false;
	event->key = events.items[next_event].key;
	event->pressed = events.items[next_event].action == ACTION_PRESS;
	next_event++;
	return true;
}

uint64_t platform_milliseconds(void)
{
	return clock_ms;
}

void platform_sleep(unsigned int milliseconds)
{
	advance_clock(milliseconds);
}

void *platform_allocate(size_t size)
{
	void *memory = calloc(1, size ? size : 1);

	if (!memory)
		platform_fail("Out of memory.");
	return memory;
}

void platform_free(void *memory)
{
	free(memory);
}

const uint8_t *platform_file(const char *name, size_t *size)
{
	(void)name;
	*size = 0;
	return NULL;
}

const char *const *platform_list_files(size_t *count)
{
	static const char *const none[] = { NULL };

	*count = 0;
	return none;
}

void platform_fail(const char *message)
{
	fprintf(stderr, "host: the app failed: %s\n", message);
	exit(1);
}

void host_trace(const char *fact, int64_t value)
{
	printf("trace %s %lld %llu\n", fact, (long long)value, (unsigned long long)clock_ms);
}

static void read_options(int argc, char **argv)
{
	for (int i = 1; i < argc; i++) {
		const char *value = i + 1 < argc ? argv[i + 1] : NULL;

		if (strcmp(argv[i], "--exact-keys") == 0) {
			options.exact_keys = 1;
			continue;
		}
		if (!value)
			stop("missing value for", argv[i]);
		if (strcmp(argv[i], "--script") == 0)
			options.script = value;
		else if (strcmp(argv[i], "--out") == 0)
			options.out = value;
		else if (strcmp(argv[i], "--frame-ms") == 0)
			options.frame_ms = (unsigned int)strtoul(value, NULL, 10);
		else if (strcmp(argv[i], "--max-ms") == 0)
			options.max_ms = strtoull(value, NULL, 10);
		else
			stop("unknown option", argv[i]);
		i++;
	}
	if (options.frame_ms == 0)
		stop("--frame-ms must be at least 1", NULL);
}

int main(int argc, char **argv)
{
	read_options(argc, argv);
	if (options.script) {
		struct steps script = read_script(options.script);

		events = firmware_events(&script);
		free(script.items);
	}
	setvbuf(stdout, NULL, _IOLBF, 0);
	app_main();
	printf("returned %llu\n", (unsigned long long)clock_ms);
	return 0;
}
