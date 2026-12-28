/* The far scenery of each mood, drawn in code when the game starts: sky, clouds, sun or moon,
 * hills, mesas or a skyline. Each picture repeats every BACKDROP_WIDTH pixels sideways. */

#include "render.h"

#include "platform.h"
#include "random.h"

#define WHOLE 65536

/* A picture being drawn: colours on a canvas, plus how much of each pixel is covered. */
struct layer {
	struct canvas canvas;
	uint8_t *cover;
};

static struct layer new_layer(int height)
{
	struct layer layer;

	layer.canvas.width = BACKDROP_WIDTH;
	layer.canvas.height = height;
	layer.canvas.pixels = platform_allocate((size_t)BACKDROP_WIDTH * (size_t)height * 4);
	layer.cover = platform_allocate((size_t)BACKDROP_WIDTH * (size_t)height);
	return layer;
}

/* The finished picture as a sprite of premultiplied pixels. */
static struct sprite finish_layer(struct layer *layer)
{
	struct sprite sprite = { layer->canvas.width, layer->canvas.height, layer->canvas.pixels, NULL };
	size_t count = (size_t)sprite.width * (size_t)sprite.height;

	for (size_t i = 0; i < count; i++) {
		unsigned int cover = layer->cover[i];
		uint32_t colour = scale_colour(sprite.pixels[i], cover + (cover >> 7));

		sprite.pixels[i] = cover ? ((uint32_t)cover << 24) | colour : 0;
	}
	platform_free(layer->cover);
	return sprite;
}

static void cover_rect(struct layer *layer, int x, int y, int width, int height, uint32_t colour)
{
	for (int row = y; row < y + height; row++) {
		for (int column = x; column < x + width; column++) {
			int wrapped = (column % BACKDROP_WIDTH + BACKDROP_WIDTH) % BACKDROP_WIDTH;

			if (row < 0 || row >= layer->canvas.height)
				continue;
			layer->canvas.pixels[row * BACKDROP_WIDTH + wrapped] = colour;
			layer->cover[row * BACKDROP_WIDTH + wrapped] = 255;
		}
	}
}

static uint32_t hash(uint32_t seed, uint32_t value)
{
	uint32_t x = seed ^ (value * 0x9e3779b1u);

	x ^= x >> 15;
	x *= 0x2c1b3c6du;
	x ^= x >> 12;
	x *= 0x297a2d39u;
	x ^= x >> 15;
	return x;
}

/* Smooth noise from 0 to WHOLE that repeats every BACKDROP_WIDTH pixels; `step` must divide it. */
static int32_t smooth_noise(uint32_t seed, int x, int step)
{
	int cells = BACKDROP_WIDTH / step;
	int cell = x / step;
	int64_t along = (int64_t)(x % step) * WHOLE / step;
	int64_t smooth = along * along / WHOLE * (3 * WHOLE - 2 * along) / WHOLE;
	int32_t from = (int32_t)(hash(seed, (uint32_t)(cell % cells)) & 0xffff);
	int32_t to = (int32_t)(hash(seed, (uint32_t)((cell + 1) % cells)) & 0xffff);

	return from + (int32_t)((to - from) * smooth / WHOLE);
}

/* Rolling ground: noise at four scales, from 0 to WHOLE. */
static int32_t ridge(uint32_t seed, int x)
{
	return (smooth_noise(seed, x, 320) * 8 + smooth_noise(seed + 1, x, 160) * 4 +
		smooth_noise(seed + 2, x, 80) * 2 + smooth_noise(seed + 3, x, 40)) / 15;
}

/* One column of a silhouette whose top is `top` (in 1/256 rows), shaded from `upper` at the
 * top of the layer to `lower` at its bottom. */
static void silhouette_column(struct layer *layer, int x, int32_t top, uint32_t upper,
			      uint32_t lower)
{
	int height = layer->canvas.height;

	for (int row = top >> 8; row < height; row++) {
		size_t index = (size_t)row * BACKDROP_WIDTH + (size_t)x;
		unsigned int cover = row == top >> 8 ? 255 - (unsigned int)(top & 255) : 255;

		if (row < 0)
			continue;
		layer->canvas.pixels[index] = blend(upper, lower, (unsigned int)(row * 255 / height));
		if (cover > layer->cover[index])
			layer->cover[index] = (uint8_t)cover;
	}
}

static void sky_gradient(struct layer *sky, const uint32_t *stops, int count)
{
	for (int row = 0; row < SKY_HEIGHT; row++) {
		int position = row * (count - 1) * 256 / HORIZON;
		int stop = position / 256 < count - 1 ? position / 256 : count - 2;
		unsigned int along = (unsigned int)(position - stop * 256);

		cover_rect(sky, 0, row, BACKDROP_WIDTH, 1,
			   blend(stops[stop], stops[stop + 1], along > 255 ? 255 : along));
	}
}

/* Circles drawn at x and one period away, so that they join up where the picture repeats. */
static void wrapped_circle(struct layer *layer, int x, int y, int radius, uint32_t colour,
			   unsigned int alpha)
{
	fill_circle(&layer->canvas, x, y, radius, colour, alpha);
	fill_circle(&layer->canvas, x - BACKDROP_WIDTH, y, radius, colour, alpha);
	fill_circle(&layer->canvas, x + BACKDROP_WIDTH, y, radius, colour, alpha);
}

static void clouds(struct layer *sky, struct random *random)
{
	for (int cloud = 0; cloud < 9; cloud++) {
		int x = random_between(random, 0, BACKDROP_WIDTH);
		int y = random_between(random, 34, HORIZON - 70);
		int size = random_between(random, 12, 22);

		for (int puff = 0; puff < 6; puff++) {
			int dx = random_between(random, -size * 2, size * 2);
			int radius = size - (dx < 0 ? -dx : dx) / 4 + random_between(random, -3, 3);

			wrapped_circle(sky, x + dx, y + 4, radius, 0x9cc4e4, 150);
			wrapped_circle(sky, x + dx, y, radius, 0xffffff, 225);
		}
	}
}

static void stars(struct layer *sky, struct random *random)
{
	for (int star = 0; star < 260; star++) {
		int x = random_between(random, 0, BACKDROP_WIDTH - 1);
		int y = random_between(random, 0, HORIZON - 30);
		uint32_t *pixel = &sky->canvas.pixels[y * BACKDROP_WIDTH + x];

		*pixel = blend(*pixel, 0xfff8e8, (unsigned int)random_between(random, 60, 255) *
						(unsigned int)(HORIZON - y) / HORIZON);
	}
}

static void sun(struct layer *sky, int x, int y, int radius, uint32_t top, uint32_t bottom)
{
	wrapped_circle(sky, x, y, radius * 3, bottom, 30);
	wrapped_circle(sky, x, y, radius * 2, bottom, 40);
	for (int row = -radius; row < radius; row++) {
		uint32_t colour = blend(top, bottom, (unsigned int)((row + radius) * 255 / (2 * radius)));
		int stripe = row > radius / 5 && (row % 7 + 7) % 7 < 1 + (row - radius / 5) * 3 / radius;

		for (int column = -radius; column < radius; column++) {
			int inside = column * column + row * row < radius * radius;

			if (inside && !stripe)
				sky->canvas.pixels[(y + row) * BACKDROP_WIDTH + x + column] = colour;
		}
	}
}

static void moon(struct layer *sky, int x, int y)
{
	wrapped_circle(sky, x, y, 40, 0x8a7ad0, 22);
	wrapped_circle(sky, x, y, 17, 0xf4f1e0, 255);
	wrapped_circle(sky, x + 7, y - 4, 15, 0x0c1024, 255);
}

static void hills(struct layer *layer, uint32_t seed, int low, int high, uint32_t upper,
		  uint32_t lower)
{
	for (int x = 0; x < BACKDROP_WIDTH; x++) {
		int32_t height = low * 256 + (int32_t)((int64_t)ridge(seed, x) * (high - low) * 256 / WHOLE);

		silhouette_column(layer, x, layer->canvas.height * 256 - height, upper, lower);
	}
}

/* Flat-topped rocks with steep sides, over low ground. */
static void mesas(struct layer *layer, uint32_t seed, uint32_t upper, uint32_t lower)
{
	for (int x = 0; x < BACKDROP_WIDTH; x++) {
		int32_t base = smooth_noise(seed, x, 160);
		int32_t steep = (base - WHOLE * 45 / 100) * 6;
		int32_t plateau = steep < 0 ? 0 : steep > WHOLE ? WHOLE : steep;
		int32_t height = 10 * 256 + (int32_t)((int64_t)plateau * 70 * 256 / WHOLE) +
				 ridge(seed + 9, x) * 8 * 256 / WHOLE;

		silhouette_column(layer, x, layer->canvas.height * 256 - height, upper, lower);
	}
}

static void skyline(struct layer *layer, struct random *random, int low, int high, uint32_t wall,
		    int window_size, unsigned int lit_percent)
{
	for (int x = 0; x < BACKDROP_WIDTH;) {
		int width = random_between(random, 18, 54);
		int height = random_between(random, low, high);
		int top = layer->canvas.height - height;

		cover_rect(layer, x, top, width - 2, height, wall);
		for (int row = top + 4; row < layer->canvas.height - 4; row += window_size * 2) {
			for (int column = x + 3; column < x + width - 4; column += window_size * 2) {
				uint32_t roll = random_below(random, 100);

				if (roll < lit_percent)
					cover_rect(layer, column, row, window_size, window_size,
						   roll % 4 ? 0xffd27a : 0x8fe3ff);
			}
		}
		if (height > high * 4 / 5)
			cover_rect(layer, x + width / 2, top - 6, 1, 6, 0x55627a);
		x += width;
	}
}

static void sea(struct layer *layer, struct random *random)
{
	int top = layer->canvas.height - 16;

	for (int row = top; row < layer->canvas.height; row++)
		cover_rect(layer, 0, row, BACKDROP_WIDTH, 1,
			   blend(0x3f8cc4, 0x2a6a9c, (unsigned int)((row - top) * 255 / 16)));
	for (int glint = 0; glint < 90; glint++)
		cover_rect(layer, random_between(random, 0, BACKDROP_WIDTH),
			   random_between(random, top + 1, layer->canvas.height - 1),
			   random_between(random, 3, 9), 1, 0xd8f0ff);
}

static void build_day(struct layer *sky, struct layer *far,
		      struct layer *near, struct random *random)
{
	static const uint32_t gradient[] = { 0x2f78c8, 0x5fa6e0, 0xb4e0ff };

	sky_gradient(sky, gradient, 3);
	clouds(sky, random);
	hills(far, 101, 0, 64, 0x86aec4, 0x9cc2d4);
	sea(far, random);
	hills(near, 202, 4, 30, 0x4f9a45, 0x3c7f39);
}

static void build_dusk(struct layer *sky, struct layer *far,
		       struct layer *near, struct random *random)
{
	static const uint32_t gradient[] = { 0x1d1440, 0x5a2a6a, 0xc44a62, 0xff9a52 };

	sky_gradient(sky, gradient, 4);
	stars(sky, random);
	sun(sky, 420, HORIZON - 34, 56, 0xfff1a8, 0xff6a3a);
	mesas(far, 303, 0x5a2648, 0x7a3448);
	hills(near, 404, 2, 22, 0x8a4434, 0x6a3428);
}

static void build_night(struct layer *sky, struct layer *far,
			struct layer *near, struct random *random)
{
	static const uint32_t gradient[] = { 0x03050c, 0x0c1024, 0x241a46, 0x46306a };

	sky_gradient(sky, gradient, 4);
	stars(sky, random);
	moon(sky, 900, 56);
	skyline(far, random, 24, 100, 0x1c2244, 2, 22);
	skyline(near, random, 8, 46, 0x0d1222, 3, 30);
}

void backdrop_build(struct backdrop *backdrop, enum mood mood)
{
	struct layer sky = new_layer(SKY_HEIGHT);
	struct layer far = new_layer(FAR_HEIGHT);
	struct layer near = new_layer(NEAR_HEIGHT);
	struct random random;

	random_seed(&random, 1000 + (uint32_t)mood);
	if (mood == MOOD_DAY)
		build_day(&sky, &far, &near, &random);
	else if (mood == MOOD_DUSK)
		build_dusk(&sky, &far, &near, &random);
	else
		build_night(&sky, &far, &near, &random);
	for (size_t i = 0; i < (size_t)BACKDROP_WIDTH * SKY_HEIGHT; i++)
		sky.cover[i] = 255;
	backdrop->sky = finish_layer(&sky);
	backdrop->far = finish_layer(&far);
	backdrop->near = finish_layer(&near);
}
