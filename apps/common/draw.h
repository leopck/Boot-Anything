/* Drawing on a picture of 0x00RRGGBB pixels: rectangles, gradients, text and sprites.
 *
 * Everything clips to the canvas, so callers may draw partly or wholly outside it.
 */

#ifndef COMMON_DRAW_H
#define COMMON_DRAW_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Boot-Anything's colours (ipxe/menu_gui.c). */
#define COLOUR_BACKGROUND 0x0e1214
#define COLOUR_TEXT 0xece9e2
#define COLOUR_MUTED 0x8e9a9e
#define COLOUR_ACCENT 0xf2a65a
#define COLOUR_SELECTED 0x222b2f
#define COLOUR_PANEL 0x151b1e
#define COLOUR_LINE 0x2a3438

#define OPAQUE 255

struct canvas {
	uint32_t *pixels;
	int width;
	int height;
};

/* A glyph within a font. */
struct glyph {
	uint32_t offset;  /* of its coverage bytes */
	int8_t left;      /* from pen position to left edge */
	int8_t top;       /* from baseline to top edge, negative above */
	uint8_t width;
	uint8_t height;
	uint16_t advance; /* in 1/64 pixels */
};

/* A font covering printable ASCII; characters that a font leaves out are drawn as nothing. */
struct font {
	const struct glyph *glyphs; /* from the space character, one per phase */
	const uint8_t *coverage;
	unsigned int phases;        /* horizontal positions per pixel at which glyphs are stored */
	int ascent;
	int descent;
};

/* In fonts.c, made by fonts.py. */
extern const struct font font_small, font_body, font_heading, font_big, font_title, font_huge;
extern const struct font font_mono, font_mono_big;

/* A picture with transparency, as premultiplied 0xAARRGGBB, and a copy of half the size that
 * makes shrunken drawing look smooth. */
struct sprite {
	int width;
	int height;
	uint32_t *pixels;
	struct sprite *half;
};

/* A sprite as a script stores it in a program: a palette and run-length coded palette indexes.
 * A code byte below 128 is followed by that many plus one indexes; a code byte of 128 or more
 * is followed by one index, repeated (code - 127) times. */
struct packed_sprite {
	uint16_t width;
	uint16_t height;
	const uint32_t *palette;
	const uint8_t *codes;
};

/* Colours */
uint32_t blend(uint32_t under, uint32_t over, unsigned int alpha);
uint32_t scale_colour(uint32_t colour, unsigned int factor); /* factor 256 keeps it */

/* Shapes */
void fill_rect(const struct canvas *canvas, int x, int y, int width, int height, uint32_t colour);
void tint_rect(const struct canvas *canvas, int x, int y, int width, int height, uint32_t colour,
	       unsigned int alpha);
void fill_gradient(const struct canvas *canvas, int x, int y, int width, int height, uint32_t top,
		   uint32_t bottom);
void fill_rounded(const struct canvas *canvas, int x, int y, int width, int height, int radius,
		  uint32_t colour, unsigned int alpha);
void outline_rounded(const struct canvas *canvas, int x, int y, int width, int height, int radius,
		     uint32_t colour, unsigned int alpha);
/* One row from left to right, both in 1/256 pixels, with smooth ends. */
void fill_span(const struct canvas *canvas, int y, int32_t left, int32_t right, uint32_t colour);
void fill_circle(const struct canvas *canvas, int centre_x, int centre_y, int radius,
		 uint32_t colour, unsigned int alpha);

/* Text. x is where the pen starts and baseline the line the letters stand on. */
int text_width(const struct font *font, const char *text);
void draw_text(const struct canvas *canvas, const struct font *font, int x, int baseline,
	       uint32_t colour, const char *text);
void draw_text_centred(const struct canvas *canvas, const struct font *font, int centre_x,
		       int baseline, uint32_t colour, const char *text);
void draw_text_right(const struct canvas *canvas, const struct font *font, int right, int baseline,
		     uint32_t colour, const char *text);
/* Text that fades from one colour at the top of the font to another at the baseline, leaning
 * right by one pixel every `slant` rows (0 for upright), over a soft dark shadow. */
void draw_title(const struct canvas *canvas, const struct font *font, int centre_x, int baseline,
		uint32_t top, uint32_t bottom, int slant, const char *text);
/* Wraps at spaces to fit `width`. Returns the baseline below the last line. */
int draw_paragraph(const struct canvas *canvas, const struct font *font, int x, int baseline,
		   int width, int line_height, uint32_t colour, const char *text);

/* Sprites */
void unpack_sprite(struct sprite *sprite, const struct packed_sprite *packed);
void draw_sprite(const struct canvas *canvas, const struct sprite *sprite, int x, int y,
		 unsigned int alpha);
/* Repeated sideways across the whole canvas, starting `offset` pixels into the sprite, and cut
 * off at row `clip_bottom` and below. */
void draw_sprite_wrapped(const struct canvas *canvas, const struct sprite *sprite, int offset, int y,
			 int clip_bottom);
/* Shrunk or stretched into the box, which is cut off at row `clip_bottom` and below. */
void draw_sprite_scaled(const struct canvas *canvas, const struct sprite *sprite, int x, int y,
			int width, int height, int clip_bottom);

#endif /* COMMON_DRAW_H */
