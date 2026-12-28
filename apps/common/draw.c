#include "draw.h"

#include "platform.h"

/* Sprites stop getting half-size copies below this size. */
#define SMALLEST_HALF 4

static int min_int(int a, int b)
{
	return a < b ? a : b;
}

static int max_int(int a, int b)
{
	return a > b ? a : b;
}

/* 0..255 to 0..256, so that 255 means "all of it" in the shifts below. */
static unsigned int widen_alpha(unsigned int alpha)
{
	return alpha + (alpha >> 7);
}

uint32_t blend(uint32_t under, uint32_t over, unsigned int alpha)
{
	unsigned int a = widen_alpha(alpha);
	unsigned int b = 256 - a;
	uint32_t red_blue = ((over & 0xff00ff) * a + (under & 0xff00ff) * b) >> 8;
	uint32_t green = ((over & 0x00ff00) * a + (under & 0x00ff00) * b) >> 8;

	return (red_blue & 0xff00ff) | (green & 0x00ff00);
}

uint32_t scale_colour(uint32_t colour, unsigned int factor)
{
	uint32_t channels[3] = { (colour >> 16) & 0xff, (colour >> 8) & 0xff, colour & 0xff };
	uint32_t result = 0;

	for (int i = 0; i < 3; i++) {
		uint32_t value = (channels[i] * factor) >> 8;
		result = (result << 8) | (value > 255 ? 255 : value);
	}
	return result;
}

/* A premultiplied sprite pixel over a picture pixel. */
static uint32_t over_premultiplied(uint32_t under, uint32_t over)
{
	unsigned int alpha = over >> 24;
	unsigned int keep;

	if (alpha == 255)
		return over & 0xffffff;
	if (alpha == 0)
		return under;
	keep = 256 - widen_alpha(alpha);
	return (over & 0xffffff) + ((((under & 0xff00ff) * keep) >> 8) & 0xff00ff) +
	       ((((under & 0x00ff00) * keep) >> 8) & 0x00ff00);
}

/* A premultiplied pixel made fainter by `alpha`. */
static uint32_t fade_premultiplied(uint32_t pixel, unsigned int alpha)
{
	unsigned int a = widen_alpha(alpha);

	return ((((pixel >> 8) & 0xff00ff) * a) & 0xff00ff00) |
	       ((((pixel & 0xff00ff) * a) >> 8) & 0xff00ff);
}

struct box {
	int left;
	int top;
	int right; /* exclusive */
	int bottom;
};

/* The part of a rectangle on the canvas; empty when left >= right or top >= bottom. */
static struct box clip(const struct canvas *canvas, int x, int y, int width, int height)
{
	struct box box = { max_int(x, 0), max_int(y, 0), min_int(x + width, canvas->width),
			   min_int(y + height, canvas->height) };

	return box;
}

void fill_rect(const struct canvas *canvas, int x, int y, int width, int height, uint32_t colour)
{
	struct box box = clip(canvas, x, y, width, height);

	for (int row = box.top; row < box.bottom; row++) {
		uint32_t *pixel = canvas->pixels + row * canvas->width;

		for (int column = box.left; column < box.right; column++)
			pixel[column] = colour;
	}
}

void tint_rect(const struct canvas *canvas, int x, int y, int width, int height, uint32_t colour,
	       unsigned int alpha)
{
	struct box box = clip(canvas, x, y, width, height);

	for (int row = box.top; row < box.bottom; row++) {
		uint32_t *pixel = canvas->pixels + row * canvas->width;

		for (int column = box.left; column < box.right; column++)
			pixel[column] = blend(pixel[column], colour, alpha);
	}
}

void fill_gradient(const struct canvas *canvas, int x, int y, int width, int height, uint32_t top,
		   uint32_t bottom)
{
	for (int row = 0; row < height; row++) {
		unsigned int alpha = height > 1 ? (unsigned int)(row * 255 / (height - 1)) : 0;

		fill_rect(canvas, x, y + row, width, 1, blend(top, bottom, alpha));
	}
}

/* Coverage of one pixel by a rounded corner, from 16 sample points. dx and dy are whole pixels
 * from the corner's centre. */
static unsigned int corner_coverage(int dx, int dy, int radius)
{
	int limit = 64 * radius * radius;
	unsigned int inside = 0;

	for (int i = 0; i < 16; i++) {
		int sx = 8 * dx + 1 + 2 * (i % 4);
		int sy = 8 * dy + 1 + 2 * (i / 4);

		if (sx * sx + sy * sy <= limit)
			inside++;
	}
	return inside * 255 / 16;
}

/* Coverage of the pixel at (x, y) inside a rounded box at the origin. */
static unsigned int rounded_coverage(int x, int y, int width, int height, int radius)
{
	int dx;
	int dy;

	if (x < 0 || y < 0 || x >= width || y >= height)
		return 0;
	dx = x < radius ? radius - 1 - x : x - (width - radius);
	dy = y < radius ? radius - 1 - y : y - (height - radius);
	if (dx >= 0 && dy >= 0)
		return corner_coverage(dx, dy, radius);
	return 255;
}

static void blend_pixel(const struct canvas *canvas, int x, int y, uint32_t colour,
			unsigned int alpha)
{
	uint32_t *pixel;

	if (x < 0 || y < 0 || x >= canvas->width || y >= canvas->height || alpha == 0)
		return;
	pixel = canvas->pixels + y * canvas->width + x;
	*pixel = blend(*pixel, colour, alpha);
}

void fill_rounded(const struct canvas *canvas, int x, int y, int width, int height, int radius,
		  uint32_t colour, unsigned int alpha)
{
	radius = min_int(radius, min_int(width, height) / 2);
	for (int row = 0; row < height; row++) {
		bool corner_row = row < radius || row >= height - radius;
		int straight_left = corner_row ? radius : 0;
		int straight_right = corner_row ? width - radius : width;

		for (int column = 0; column < straight_left; column++) {
			unsigned int coverage = rounded_coverage(column, row, width, height, radius);

			blend_pixel(canvas, x + column, y + row, colour, coverage * alpha / 255);
			coverage = rounded_coverage(width - 1 - column, row, width, height, radius);
			blend_pixel(canvas, x + width - 1 - column, y + row, colour,
				    coverage * alpha / 255);
		}
		if (alpha == OPAQUE)
			fill_rect(canvas, x + straight_left, y + row, straight_right - straight_left, 1,
				  colour);
		else
			tint_rect(canvas, x + straight_left, y + row, straight_right - straight_left, 1,
				  colour, alpha);
	}
}

void outline_rounded(const struct canvas *canvas, int x, int y, int width, int height, int radius,
		     uint32_t colour, unsigned int alpha)
{
	radius = min_int(radius, min_int(width, height) / 2);
	for (int row = 0; row < height; row++) {
		bool edge_row = row <= radius || row >= height - 1 - radius;

		for (int column = 0; column < width; column++) {
			int outer;
			int inner;

			if (!edge_row && column > radius && column < width - 1 - radius) {
				column = width - 2 - radius;
				continue;
			}
			outer = (int)rounded_coverage(column, row, width, height, radius);
			inner = (int)rounded_coverage(column - 1, row - 1, width - 2, height - 2,
						      max_int(radius - 1, 1));
			if (outer > inner)
				blend_pixel(canvas, x + column, y + row, colour,
					    (unsigned int)(outer - inner) * alpha / 255);
		}
	}
}

void fill_span(const struct canvas *canvas, int y, int32_t left, int32_t right, uint32_t colour)
{
	uint32_t *row;
	int first;
	int last;

	if (y < 0 || y >= canvas->height || right <= left)
		return;
	row = canvas->pixels + y * canvas->width;
	left = left < 0 ? 0 : left;
	right = right > canvas->width * 256 ? canvas->width * 256 : right;
	if (right <= left)
		return;
	first = left >> 8;
	last = (right - 1) >> 8;
	if (first == last) {
		row[first] = blend(row[first], colour, (unsigned int)min_int(right - left, 255));
		return;
	}
	row[first] = blend(row[first], colour, (unsigned int)min_int(256 - (left & 255), 255));
	for (int x = first + 1; x < last; x++)
		row[x] = colour;
	row[last] = blend(row[last], colour, (unsigned int)min_int(right - last * 256, 255));
}

static void draw_coverage(const struct canvas *canvas, int x, int y, int width, int height,
			  const uint8_t *coverage, uint32_t colour, unsigned int alpha)
{
	struct box box = clip(canvas, x, y, width, height);

	for (int row = box.top; row < box.bottom; row++) {
		const uint8_t *source = coverage + (row - y) * width - x;
		uint32_t *pixel = canvas->pixels + row * canvas->width;

		for (int column = box.left; column < box.right; column++) {
			unsigned int amount = source[column] * alpha / 255;

			if (amount)
				pixel[column] = blend(pixel[column], colour, amount);
		}
	}
}

void fill_circle(const struct canvas *canvas, int centre_x, int centre_y, int radius,
		 uint32_t colour, unsigned int alpha)
{
	for (int dy = 0; dy < radius; dy++) {
		for (int dx = 0; dx < radius; dx++) {
			unsigned int amount = corner_coverage(dx, dy, radius) * alpha / 255;

			blend_pixel(canvas, centre_x + dx, centre_y + dy, colour, amount);
			blend_pixel(canvas, centre_x - 1 - dx, centre_y + dy, colour, amount);
			blend_pixel(canvas, centre_x + dx, centre_y - 1 - dy, colour, amount);
			blend_pixel(canvas, centre_x - 1 - dx, centre_y - 1 - dy, colour, amount);
		}
	}
}

static const struct glyph *find_glyph(const struct font *font, char character, unsigned int phase)
{
	if (character < ' ' || character > '~')
		character = '?';
	return &font->glyphs[(unsigned int)(character - ' ') * font->phases + phase];
}

static int text_width_of(const struct font *font, const char *text, size_t length)
{
	int width = 0;

	while (length--)
		width += find_glyph(font, *(text++), 0)->advance;
	return (width + 32) / 64;
}

static size_t text_length(const char *text)
{
	size_t length = 0;

	while (text[length])
		length++;
	return length;
}

int text_width(const struct font *font, const char *text)
{
	return text_width_of(font, text, text_length(text));
}

/* How text is painted: a colour from top to bottom of the font, and how much it leans. */
struct ink {
	uint32_t top;
	uint32_t bottom;
	int slant;
	unsigned int alpha;
};

static void draw_glyph(const struct canvas *canvas, const struct font *font, const struct glyph *glyph,
		       int x, int baseline, const struct ink *ink)
{
	int height = font->ascent + font->descent;
	const uint8_t *coverage = font->coverage + glyph->offset;

	for (int row = 0; row < glyph->height; row++) {
		int y = baseline + glyph->top + row;
		int lean = ink->slant ? (baseline - y) / ink->slant : 0;
		int depth = y - (baseline - font->ascent);
		unsigned int shade = (unsigned int)max_int(0, min_int(255, depth * 255 / height));
		uint32_t colour = blend(ink->top, ink->bottom, shade);

		draw_coverage(canvas, x + glyph->left + lean, y, glyph->width, 1,
			      coverage + row * glyph->width, colour, ink->alpha);
	}
}

static void draw_text_with(const struct canvas *canvas, const struct font *font, int x, int baseline,
			   const struct ink *ink, const char *text, size_t length)
{
	unsigned int step = 64 / font->phases;
	int pen = x * 64;

	while (length--) {
		/* Nearest position at which glyphs are stored */
		int position = (pen + (int)step / 2) / (int)step;
		const struct glyph *glyph =
			find_glyph(font, *(text++), (unsigned int)position % font->phases);

		if (glyph->width)
			draw_glyph(canvas, font, glyph, position / (int)font->phases, baseline, ink);
		pen += glyph->advance;
	}
}

void draw_text(const struct canvas *canvas, const struct font *font, int x, int baseline,
	       uint32_t colour, const char *text)
{
	struct ink ink = { colour, colour, 0, OPAQUE };

	draw_text_with(canvas, font, x, baseline, &ink, text, text_length(text));
}

void draw_text_centred(const struct canvas *canvas, const struct font *font, int centre_x,
		       int baseline, uint32_t colour, const char *text)
{
	draw_text(canvas, font, centre_x - text_width(font, text) / 2, baseline, colour, text);
}

void draw_text_right(const struct canvas *canvas, const struct font *font, int right, int baseline,
		     uint32_t colour, const char *text)
{
	draw_text(canvas, font, right - text_width(font, text), baseline, colour, text);
}

void draw_title(const struct canvas *canvas, const struct font *font, int centre_x, int baseline,
		uint32_t top, uint32_t bottom, int slant, const char *text)
{
	size_t length = text_length(text);
	int x = centre_x - text_width_of(font, text, length) / 2;
	struct ink shadow = { 0, 0, slant, 110 };
	struct ink ink = { top, bottom, slant, OPAQUE };

	draw_text_with(canvas, font, x + 3, baseline + 4, &shadow, text, length);
	draw_text_with(canvas, font, x + 1, baseline + 2, &shadow, text, length);
	draw_text_with(canvas, font, x, baseline, &ink, text, length);
}

int draw_paragraph(const struct canvas *canvas, const struct font *font, int x, int baseline,
		   int width, int line_height, uint32_t colour, const char *text)
{
	struct ink ink = { colour, colour, 0, OPAQUE };
	const char *end = text + text_length(text);
	const char *line = text;

	while (line < end) {
		const char *line_end = line;

		do {
			const char *word_end = line_end + (*line_end == ' ');

			while (word_end < end && *word_end != ' ' && *word_end != '\n')
				word_end++;
			if (line_end != line &&
			    text_width_of(font, line, (size_t)(word_end - line)) > width)
				break;
			line_end = word_end;
		} while (line_end < end && *line_end != '\n');
		draw_text_with(canvas, font, x, baseline, &ink, line, (size_t)(line_end - line));
		baseline += line_height;
		line = line_end + 1;
	}
	return baseline;
}

/* A copy at half the size, each pixel the average of four. */
static struct sprite *halve_sprite(const struct sprite *sprite)
{
	struct sprite *half = platform_allocate(sizeof(*half));

	half->width = sprite->width / 2;
	half->height = sprite->height / 2;
	half->pixels = platform_allocate((size_t)half->width * (size_t)half->height * 4);
	for (int y = 0; y < half->height; y++) {
		for (int x = 0; x < half->width; x++) {
			const uint32_t *source = sprite->pixels + 2 * y * sprite->width + 2 * x;
			uint32_t corners[4] = { source[0], source[1], source[sprite->width],
						source[sprite->width + 1] };
			uint32_t sum_high = 0;
			uint32_t sum_low = 0;

			/* Alpha and green, then red and blue, two channels per addition. */
			for (int i = 0; i < 4; i++) {
				sum_high += (corners[i] >> 8) & 0xff00ff;
				sum_low += corners[i] & 0xff00ff;
			}
			half->pixels[y * half->width + x] = (((sum_high >> 2) & 0xff00ff) << 8) |
							   ((sum_low >> 2) & 0xff00ff);
		}
	}
	return half;
}

void unpack_sprite(struct sprite *sprite, const struct packed_sprite *packed)
{
	size_t count = (size_t)packed->width * packed->height;
	const uint8_t *code = packed->codes;
	size_t done = 0;

	sprite->width = packed->width;
	sprite->height = packed->height;
	sprite->pixels = platform_allocate(count * 4);
	while (done < count) {
		unsigned int run = *(code++);

		if (run >= 128) {
			uint32_t colour = packed->palette[*(code++)];

			for (run -= 127; run && done < count; run--)
				sprite->pixels[done++] = colour;
		} else {
			for (run += 1; run && done < count; run--)
				sprite->pixels[done++] = packed->palette[*(code++)];
		}
	}
	sprite->half = NULL;
	for (struct sprite *level = sprite; level->width >= 2 * SMALLEST_HALF &&
					    level->height >= 2 * SMALLEST_HALF;
	     level = level->half)
		level->half = halve_sprite(level);
}

void draw_sprite(const struct canvas *canvas, const struct sprite *sprite, int x, int y,
		 unsigned int alpha)
{
	struct box box = clip(canvas, x, y, sprite->width, sprite->height);

	for (int row = box.top; row < box.bottom; row++) {
		const uint32_t *source = sprite->pixels + (row - y) * sprite->width - x;
		uint32_t *pixel = canvas->pixels + row * canvas->width;

		for (int column = box.left; column < box.right; column++) {
			uint32_t over = source[column];

			if (alpha != OPAQUE)
				over = fade_premultiplied(over, alpha);
			pixel[column] = over_premultiplied(pixel[column], over);
		}
	}
}

void draw_sprite_wrapped(const struct canvas *canvas, const struct sprite *sprite, int offset, int y,
			 int clip_bottom)
{
	struct box box = clip(canvas, 0, y, canvas->width, sprite->height);

	offset %= sprite->width;
	offset += offset < 0 ? sprite->width : 0;
	box.bottom = min_int(box.bottom, clip_bottom);
	for (int row = box.top; row < box.bottom; row++) {
		const uint32_t *source = sprite->pixels + (row - y) * sprite->width;
		uint32_t *pixel = canvas->pixels + row * canvas->width;
		int column = offset;

		for (int x = 0; x < canvas->width; x++) {
			pixel[x] = over_premultiplied(pixel[x], source[column]);
			column = column + 1 == sprite->width ? 0 : column + 1;
		}
	}
}

void draw_sprite_scaled(const struct canvas *canvas, const struct sprite *sprite, int x, int y,
			int width, int height, int clip_bottom)
{
	const struct sprite *level = sprite;
	struct box box = clip(canvas, x, y, width, height);
	uint32_t step_x;
	uint32_t step_y;

	if (width <= 0 || height <= 0)
		return;
	while (level->half && level->half->width >= width && level->half->height >= height)
		level = level->half;
	step_x = ((uint32_t)level->width << 16) / (uint32_t)width;
	step_y = ((uint32_t)level->height << 16) / (uint32_t)height;
	box.bottom = min_int(box.bottom, clip_bottom);
	for (int row = box.top; row < box.bottom; row++) {
		uint32_t source_y = ((uint32_t)(row - y) * step_y + step_y / 2) >> 16;
		const uint32_t *source = level->pixels + source_y * (uint32_t)level->width;
		uint32_t *pixel = canvas->pixels + row * canvas->width;
		uint32_t source_x = (uint32_t)(box.left - x) * step_x + step_x / 2;

		for (int column = box.left; column < box.right; column++, source_x += step_x)
			pixel[column] = over_premultiplied(pixel[column], source[source_x >> 16]);
	}
}
