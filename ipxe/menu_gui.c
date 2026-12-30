/*
 * Graphical menus for iPXE on a frame buffer, and the page that text continues on after a choice.
 *
 * menu_ui.c keeps handling keys and timeouts; this file draws. What an item looks like depends on
 * its name and on the TAB-separated fields of its text:
 *
 *   tab_*          a section, shown in a row at the top; Left and Right switch between them.
 *                  The one whose label equals the menu title is the current section.
 *   ICON_*         a choice: Label, Description, then pairs of fact name and fact value. A fact
 *                  with an empty value is a heading over the facts after it. The selected
 *                  choice's description and facts fill the side panel.
 *   no name        Name, Value; or vertical space when empty.
 *   no name, last  the status line: any number of fields.
 *
 * A menu without sections shows its title instead. A list longer than the screen scrolls.
 *
 * If the setting picture.NAME holds the address of a PNG file, the panel of the choice NAME shows
 * that picture at its top. The icon stays until the picture has arrived, and if it never does.
 *
 * Everything is drawn into memory first, and only the pixels that changed are copied to the frame
 * buffer, which is often uncached and slow to write. Nothing reads the frame buffer. Movement is
 * left out where a frame would take too long on this screen, and a key press always ends the wait.
 *
 * When text follows a menu, it continues on a page in the same style: the chosen item at the top,
 * a progress bar while files download, and iPXE's own messages, unchanged, in a box below.
 */

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <stdio.h>
#include <ipxe/keys.h>
#include <ipxe/console.h>
#include <ipxe/timer.h>
#include <ipxe/profile.h>
#include <ipxe/process.h>
#include <ipxe/malloc.h>
#include <ipxe/umalloc.h>
#include <ipxe/fbcon.h>
#include <ipxe/dynui.h>
#include <ipxe/deflate.h>
#include <ipxe/image.h>
#include <ipxe/pixbuf.h>
#include <ipxe/downloader.h>
#include <ipxe/interface.h>
#include <ipxe/job.h>
#include <ipxe/uri.h>
#include <ipxe/settings.h>
#include <ipxe/menu_gui.h>

/** A glyph within a menu font */
struct gui_glyph {
	/** Offset of its coverage bytes within the unpacked assets */
	uint32_t offset;
	/** Distance from pen position to left edge */
	int8_t left;
	/** Distance from baseline to top edge (negative is above) */
	int8_t top;
	/** Width in pixels */
	uint8_t width;
	/** Height in pixels */
	uint8_t height;
	/** Pen advance in 1/64 pixels */
	uint16_t advance;
};

/** A menu font covering printable ASCII */
struct gui_font {
	/** Glyphs, starting from the space character, one per phase */
	const struct gui_glyph *glyphs;
	/** Horizontal positions per pixel at which glyphs are stored */
	unsigned int phases;
	/** Pixels per em */
	unsigned int size;
	/** Height above the baseline */
	unsigned int ascent;
	/** Depth below the baseline */
	unsigned int descent;
};

/** Fonts and icons drawn for one screen scale */
struct gui_pack {
	/** Scale in quarters: 4 is the size of a 1024x768 screen */
	unsigned int scale;
	/** Coverage of all glyphs and icons, compressed with zlib */
	const uint8_t *data;
	/** Length of compressed data */
	size_t len;
	/** Length of unpacked coverage */
	size_t raw_len;
	/** Fonts, by enum gui_font_id */
	const struct gui_font *fonts;
	/** Size of icons in list rows */
	unsigned int row_size;
	/** Size of large icons */
	unsigned int hero_size;
	/** Offset of each icon's coverage, ICON_KINDS per icon */
	const uint32_t *icons;
};

/** An icon, found by the first word of the menu item's name */
struct gui_icon {
	/** Icon name */
	const char *name;
	/** Logo colour, or zero to follow the selection */
	uint32_t colour;
};

/** An icon that is not drawn in this size */
#define ICON_MISSING 0xffffffffUL

#include "menu_gui_assets.h"

/* Layout, in pixels of a 1024x768 screen; px() scales them */
#define CONTENT_MAX_WIDTH 1152
#define MARGIN 64
#define TAB_TOP 56
#define TAB_HEIGHT 48
#define TAB_INSET 4
#define TAB_PADDING 18
#define TAB_PADDING_TIGHT 11
#define TITLE_INDENT 16
#define TITLE_BASELINE 98
#define LIST_TOP 140
#define LIST_SHARE_PERCENT 47
#define COLUMN_GAP 36
#define ROW_HEIGHT 54
#define ROW_PADDING 16
#define ROW_RADIUS 12
#define ROW_GAP 16
#define VALUE_HEIGHT 36
#define VALUE_X 156
#define SPACE_HEIGHT 18
#define KEYCAP_SIZE 24
#define KEYCAP_RADIUS 7
#define SCROLL_CONTEXT 27
#define SCROLLBAR_GAP 10
#define SCROLLBAR_WIDTH 4
#define SCROLLBAR_MIN 28
#define EDGE_FADE 30
#define PANEL_RADIUS 18
#define PANEL_PADDING 32
#define COVER_MIN 120
#define TITLE_GAP 46
#define DESCRIPTION_GAP 36
#define LINE_HEIGHT 28
#define FACT_HEIGHT 32
#define FACT_HEADING_HEIGHT 40
#define FACT_X 130
#define FACT_RULE_GAP 12
#define FOOTER_FROM_BOTTOM 62
#define FOOTER_ABOVE 30
#define FOOTER_BELOW 14
#define FOOTER_GAP 24
#define KEY_GAP 7
#define CONTENT_BOTTOM_GAP 72
#define STATUS_DOT 3
#define COUNTDOWN_BAR 96
#define COUNTDOWN_BAR_HEIGHT 4
#define PAGE_ICON_GAP 24
#define PROGRESS_GAP 48
#define PROGRESS_BAR_GAP 16
#define PROGRESS_BAR_HEIGHT 6
#define LOG_GAP 30
#define LOG_BOTTOM_GAP 40
#define LOG_PADDING_X 24
#define LOG_PADDING_Y 18

/** Share of the icon's colour in the cover, out of 256, at its top and bottom */
#define COVER_TINT_TOP 46
#define COVER_TINT_BOTTOM 22

/* Motion, in microseconds */
#define GLIDE_US 150000UL
#define FADE_US 140000UL
#define SECTION_FADE_US 180000UL
#define PICTURE_FADE_US 240000UL
/** Longest expected frame for which motion is still worth it */
#define FRAME_BUDGET_US 25000UL
/** A frame this slow turns motion off until the next screen mode */
#define SLOW_FRAME_US 60000UL

/* Pictures */
#define PICTURE_MAX_BYTES ( 1024 * 1024 )
#define PICTURE_MAX_SIDE 4096
#define PICTURE_TIMEOUT_US 5000000UL
#define PICTURE_CACHE 6

/** Name prefix of items that are sections */
#define TAB_PREFIX "tab_"

/** Smallest screen scales: each needs this many pixels of a 1024x768 screen */
#define MIN_WIDTH 1024
#define MIN_HEIGHT 768
#define MIN_SCALED_HEIGHT 700

/** Largest number of separate areas redrawn in one frame */
#define MAX_DAMAGE 8

/** A rectangle, in screen pixels */
struct gui_rect {
	int x;
	int y;
	int width;
	int height;
};

/** A value that moves smoothly from one number to another */
struct gui_motion {
	int from;
	int to;
	unsigned long start_us;
	unsigned long duration_us;
};

/** An area whose old content fades into its new content */
struct gui_fade {
	struct gui_rect area;
	unsigned long start_us;
	unsigned long duration_us;
	int active;
};

/** A row of the list: an item that is not a section, and where it sits */
struct gui_row {
	struct dynamic_item *item;
	/** Top, from the top of the list's content */
	int top;
	int height;
};

/** A section in the row at the top */
struct gui_tab {
	struct dynamic_item *item;
	int x;
	int width;
};

/** A picture for the panel, scaled to fill the panel's top */
struct gui_picture {
	char *url;
	/** Pixels, or NULL if it could not be loaded */
	uint32_t *pixels;
	int width;
	int height;
	unsigned long used;
};

/** A picture being downloaded */
struct gui_download {
	struct interface job;
	struct image *image;
	char *url;
	unsigned long start_us;
	int done;
	int rc;
};

/** What the screen shows */
enum gui_mode {
	GUI_NONE = 0,
	GUI_MENU,
	GUI_TEXT,
};

/** The screen and its pixel buffers, as 24-bit RGB */
static struct {
	struct fbcon *fbcon;
	int width;
	int height;
	/** The page as it should look */
	uint32_t *canvas;
	/** The page as last copied to the frame buffer */
	uint32_t *shown;
	/** What fades out */
	uint32_t *before;
	/** Where the console's text is, and may differ from shown */
	struct gui_rect text_area;
	enum gui_mode mode;
} screen;

/** Fonts and icons for the screen's scale */
static struct {
	const struct gui_pack *pack;
	uint8_t *coverage;
} assets;

/** Positions on the screen */
static struct {
	unsigned int scale;
	/** Left edge and width of the content */
	int left;
	int width;
	struct gui_rect tabs;
	struct gui_rect list;
	struct gui_rect panel;
	struct gui_rect footer;
	int footer_baseline;
	/** Height of the picture at the top of the panel */
	int picture_height;
} layout;

/** The menu being shown */
static struct {
	struct dynamic_ui *dynui;
	struct gui_row *rows;
	unsigned int row_count;
	int content_height;
	struct gui_tab *tabs;
	unsigned int tab_count;
	/** Index of the current section within tabs, or -1 */
	int current_tab;
	enum gui_font_id tab_font;
	int tab_padding;
	struct dynamic_item *status;
} page;

/** What moves, and what is on screen */
static struct {
	/** Index of the selected item */
	unsigned int current;
	/** Draw the whole page at the next opportunity */
	int first;
	/** The page before had sections, and where its current one was */
	int had_tabs;
	int pill_x;
	int pill_width;
	struct gui_motion highlight;
	struct gui_motion scroll;
	struct gui_motion pill_x_motion;
	struct gui_motion pill_width_motion;
	struct gui_fade fade;
	/** When the countdown ends, or 0 */
	unsigned long deadline_us;
	unsigned long countdown_us;
	/** Values as drawn */
	int drawn_highlight;
	int drawn_scroll;
	int drawn_pill_x;
	int drawn_pill_width;
	int drawn_bar;
	unsigned long drawn_seconds;
	/** Areas to redraw at the next frame */
	struct gui_rect damage[MAX_DAMAGE];
	unsigned int damage_count;
} view;

/** Measured speed of this screen */
static struct {
	/** Microseconds to draw and copy a thousand pixels */
	unsigned long kilopixel_us;
	unsigned long render_us;
	unsigned long copy_us;
	unsigned long slowest_frame_us;
	int motion;
#ifdef MENU_GUI_TIMING
	/** Pixels written to the frame buffer, in all and by the biggest frame */
	unsigned long written;
	unsigned long most_written;
#endif
} speed;

/** The page that text continues on */
static struct {
	char label[64];
	int icon;
	char status[96];
	int failed;
	int job_active;
	char file[48];
	unsigned long completed;
	unsigned long total;
	unsigned long printed;
	int drawn_bar;
	unsigned long drawn_tenths;
} text;

static struct gui_picture pictures[PICTURE_CACHE];
static struct gui_download download;
static unsigned long picture_clock;

/** Clipping rectangle for all drawing */
static struct gui_rect clip;

static void gui_text_begins ( struct fbcon *fbcon );

/** Our page over the console */
static struct fbcon_overlay gui_overlay = {
	.text = gui_text_begins,
};

/******************************************************************************
 *
 * Time
 *
 ******************************************************************************
 */

static unsigned long cycles_per_us;

/** A clock in microseconds, finer than currticks() */
static unsigned long clock_us ( void ) {
	unsigned long start;

	if ( ! cycles_per_us ) {
		start = profile_timestamp();
		udelay ( 2000 );
		cycles_per_us = ( ( profile_timestamp() - start ) / 2000 );
		if ( ! cycles_per_us )
			cycles_per_us = 1;
	}
	return ( profile_timestamp() / cycles_per_us );
}

/******************************************************************************
 *
 * Rectangles
 *
 ******************************************************************************
 */

static int rect_is_empty ( const struct gui_rect *rect ) {
	return ( ( rect->width <= 0 ) || ( rect->height <= 0 ) );
}

/** Shrink a rectangle to its overlap with another, and say if anything is left */
static int rect_clip ( struct gui_rect *rect, const struct gui_rect *limit ) {
	int right = ( rect->x + rect->width );
	int bottom = ( rect->y + rect->height );

	if ( rect->x < limit->x )
		rect->x = limit->x;
	if ( rect->y < limit->y )
		rect->y = limit->y;
	if ( right > ( limit->x + limit->width ) )
		right = ( limit->x + limit->width );
	if ( bottom > ( limit->y + limit->height ) )
		bottom = ( limit->y + limit->height );
	rect->width = ( right - rect->x );
	rect->height = ( bottom - rect->y );
	return ( ! rect_is_empty ( rect ) );
}

static int rect_overlaps ( const struct gui_rect *a, const struct gui_rect *b ) {
	struct gui_rect overlap = *a;

	return rect_clip ( &overlap, b );
}

/** Grow a rectangle to also cover another */
static void rect_join ( struct gui_rect *rect, const struct gui_rect *other ) {
	int right;
	int bottom;

	if ( rect_is_empty ( other ) )
		return;
	if ( rect_is_empty ( rect ) ) {
		*rect = *other;
		return;
	}
	right = ( rect->x + rect->width );
	bottom = ( rect->y + rect->height );
	if ( ( other->x + other->width ) > right )
		right = ( other->x + other->width );
	if ( ( other->y + other->height ) > bottom )
		bottom = ( other->y + other->height );
	if ( other->x < rect->x )
		rect->x = other->x;
	if ( other->y < rect->y )
		rect->y = other->y;
	rect->width = ( right - rect->x );
	rect->height = ( bottom - rect->y );
}

static struct gui_rect whole_screen ( void ) {
	struct gui_rect rect = { 0, 0, screen.width, screen.height };

	return rect;
}

/******************************************************************************
 *
 * Pixels
 *
 ******************************************************************************
 */

/**
 * Mix two colours
 *
 * @v under		Colour behind
 * @v over		Colour in front
 * @v alpha		Share of the colour in front, from 0 to 256
 * @ret mixed		Mixed colour
 */
static inline uint32_t mix ( uint32_t under, uint32_t over,
			     unsigned int alpha ) {
	uint32_t red_blue;
	uint32_t green;

	red_blue = ( ( ( ( over & 0xff00ff ) * alpha ) +
		       ( ( under & 0xff00ff ) * ( 256 - alpha ) ) ) >> 8 );
	green = ( ( ( ( over & 0x00ff00 ) * alpha ) +
		    ( ( under & 0x00ff00 ) * ( 256 - alpha ) ) ) >> 8 );
	return ( ( red_blue & 0xff00ff ) | ( green & 0x00ff00 ) );
}

/** Turn coverage from 0 to 255 into an alpha from 0 to 256 */
static inline unsigned int coverage_alpha ( unsigned int coverage ) {
	return ( coverage + ( coverage >> 7 ) );
}

static inline uint32_t * canvas_pixel ( int x, int y ) {
	return &screen.canvas[ ( y * screen.width ) + x ];
}

static void fill_rect ( int x, int y, int width, int height,
			uint32_t colour ) {
	struct gui_rect rect = { x, y, width, height };
	uint32_t *pixel;
	int row;
	int column;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	for ( row = 0 ; row < rect.height ; row++ ) {
		pixel = canvas_pixel ( rect.x, ( rect.y + row ) );
		for ( column = 0 ; column < rect.width ; column++ )
			*(pixel++) = colour;
	}
}

/** Mix a colour into a rectangle, with an alpha from 0 to 256 per row */
static void shade_rows ( int x, int y, int width, int height, uint32_t colour,
			 unsigned int ( * alpha ) ( int row, int height ) ) {
	struct gui_rect rect = { x, y, width, height };
	uint32_t *pixel;
	unsigned int share;
	int row;
	int column;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	for ( row = rect.y ; row < ( rect.y + rect.height ) ; row++ ) {
		share = alpha ( ( row - y ), height );
		pixel = canvas_pixel ( rect.x, row );
		for ( column = 0 ; column < rect.width ; column++, pixel++ )
			*pixel = mix ( *pixel, colour, share );
	}
}

/**
 * Coverage of one pixel by a rounded corner, from 16 sample points
 *
 * @v dx		Whole pixels from the corner's centre
 * @v dy		Whole pixels from the corner's centre
 * @v radius		Corner radius in pixels
 * @ret coverage	Coverage, from 0 to 255
 */
static unsigned int corner_coverage ( int dx, int dy, int radius ) {
	int limit = ( 64 * radius * radius );
	unsigned int inside = 0;
	int sx;
	int sy;
	int i;

	for ( i = 0 ; i < 16 ; i++ ) {
		/* Sample positions in 1/8 pixels: 1, 3, 5, 7 */
		sx = ( ( 8 * dx ) + 1 + ( 2 * ( i % 4 ) ) );
		sy = ( ( 8 * dy ) + 1 + ( 2 * ( i / 4 ) ) );
		if ( ( ( sx * sx ) + ( sy * sy ) ) <= limit )
			inside++;
	}
	return ( ( inside * 255 ) / 16 );
}

/** Distance of a pixel into a rounded corner, or -1 outside the corners */
static inline int corner_distance ( int offset, int length, int radius ) {
	if ( offset < radius )
		return ( radius - 1 - offset );
	if ( offset >= ( length - radius ) )
		return ( offset - ( length - radius ) );
	return -1;
}

/**
 * Draw a box with rounded corners, coloured by a function of the row
 *
 * @v box		Box
 * @v radius		Corner radius
 * @v square_bottom	Leave the bottom corners square
 * @v colour		Colour of each row, from its distance to the top
 */
static void draw_shaded_box ( const struct gui_rect *box, int radius,
			      int square_bottom,
			      uint32_t ( * colour ) ( int row ) ) {
	struct gui_rect rect = *box;
	uint32_t *pixel;
	uint32_t row_colour;
	unsigned int coverage;
	int x;
	int y;
	int dx;
	int dy;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	for ( y = rect.y ; y < ( rect.y + rect.height ) ; y++ ) {
		row_colour = colour ( y - box->y );
		dy = corner_distance ( ( y - box->y ), box->height, radius );
		if ( square_bottom && ( ( y - box->y ) >= radius ) )
			dy = -1;
		pixel = canvas_pixel ( rect.x, y );
		for ( x = rect.x ; x < ( rect.x + rect.width ) ; x++ ) {
			dx = ( ( dy < 0 ) ? -1 :
			       corner_distance ( ( x - box->x ), box->width,
						 radius ) );
			if ( dx < 0 ) {
				*(pixel++) = row_colour;
				continue;
			}
			coverage = corner_coverage ( dx, dy, radius );
			*pixel = mix ( *pixel, row_colour,
				       coverage_alpha ( coverage ) );
			pixel++;
		}
	}
}

static uint32_t box_colour;

static uint32_t plain_row ( int row __unused ) {
	return box_colour;
}

static void draw_rounded_box ( int x, int y, int width, int height,
			       int radius, uint32_t colour ) {
	struct gui_rect box = { x, y, width, height };

	box_colour = colour;
	draw_shaded_box ( &box, radius, 0, plain_row );
}

/** Draw coverage bytes in a colour */
static void draw_coverage ( int x, int y, int width, int height,
			    const uint8_t *coverage, uint32_t colour ) {
	struct gui_rect rect = { x, y, width, height };
	const uint8_t *source;
	uint32_t *pixel;
	unsigned int value;
	int row;
	int column;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	for ( row = rect.y ; row < ( rect.y + rect.height ) ; row++ ) {
		source = ( coverage + ( ( row - y ) * width ) +
			   ( rect.x - x ) );
		pixel = canvas_pixel ( rect.x, row );
		for ( column = 0 ; column < rect.width ; column++, pixel++ ) {
			value = *(source++);
			if ( value )
				*pixel = mix ( *pixel, colour,
					       coverage_alpha ( value ) );
		}
	}
}

/******************************************************************************
 *
 * Copying to the frame buffer
 *
 ******************************************************************************
 */

/** Raw frame buffer colour; the screen has eight bits per component */
static inline uint32_t raw_colour ( const struct fbcon_colour_map *map,
				    uint32_t rgb ) {
	return ( ( ( ( rgb >> 16 ) & 0xff ) << map->red_lsb ) |
		 ( ( ( rgb >> 8 ) & 0xff ) << map->green_lsb ) |
		 ( ( rgb & 0xff ) << map->blue_lsb ) );
}

static inline uint32_t * frame_buffer_pixel ( int x, int y ) {
	struct fbcon *fbcon = screen.fbcon;

	return ( fbcon->start + ( y * fbcon->pixel->stride ) +
		 ( x * sizeof ( uint32_t ) ) );
}

/**
 * Copy part of the canvas to the frame buffer
 *
 * @v area		Area to copy
 * @v all		Copy every pixel, not only those that changed
 */
static void present ( const struct gui_rect *area, int all ) {
	const struct fbcon_colour_map *map = screen.fbcon->map;
	struct gui_rect rect = *area;
	struct gui_rect limit = whole_screen();
	uint32_t *canvas;
	uint32_t *shown;
	uint32_t *frame;
	int row;
	int column;

	if ( ! rect_clip ( &rect, &limit ) )
		return;
	for ( row = rect.y ; row < ( rect.y + rect.height ) ; row++ ) {
		canvas = canvas_pixel ( rect.x, row );
		shown = &screen.shown[ ( row * screen.width ) + rect.x ];
		frame = frame_buffer_pixel ( rect.x, row );
		for ( column = 0 ; column < rect.width ; column++ ) {
			if ( all || ( canvas[column] != shown[column] ) ) {
				frame[column] = raw_colour ( map,
							     canvas[column] );
				shown[column] = canvas[column];
#ifdef MENU_GUI_TIMING
				speed.written++;
#endif
			}
		}
	}
}

/** Keep a copy of what is on screen in an area, for fading out */
static void keep_before ( const struct gui_rect *area ) {
	struct gui_rect rect = *area;
	struct gui_rect limit = whole_screen();
	size_t offset;
	int row;

	if ( ! rect_clip ( &rect, &limit ) )
		return;
	for ( row = rect.y ; row < ( rect.y + rect.height ) ; row++ ) {
		offset = ( ( row * screen.width ) + rect.x );
		memcpy ( &screen.before[offset], &screen.shown[offset],
			 ( rect.width * sizeof ( uint32_t ) ) );
	}
}

/** Mix what was on screen into the canvas, within the clipping area */
static void fade_from_before ( const struct gui_rect *area,
			       unsigned int alpha ) {
	struct gui_rect rect = *area;
	uint32_t *pixel;
	uint32_t *old;
	int row;
	int column;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	for ( row = rect.y ; row < ( rect.y + rect.height ) ; row++ ) {
		pixel = canvas_pixel ( rect.x, row );
		old = &screen.before[ ( row * screen.width ) + rect.x ];
		for ( column = 0 ; column < rect.width ; column++ ) {
			pixel[column] = mix ( old[column], pixel[column],
					      alpha );
		}
	}
}

/** Allocate pixel buffers for the screen's size */
static int screen_prepare ( struct fbcon *fbcon ) {
	struct fbcon_geometry *pixel = fbcon->pixel;
	int width = pixel->width;
	int height = pixel->height;
	size_t len = ( width * height * sizeof ( uint32_t ) );

	screen.fbcon = fbcon;
	if ( screen.canvas && ( screen.width == width ) &&
	     ( screen.height == height ) )
		return 0;
	ufree ( screen.canvas );
	screen.canvas = umalloc ( 3 * len );
	if ( ! screen.canvas ) {
		screen.width = screen.height = 0;
		return -ENOMEM;
	}
	screen.shown = ( ( ( void * ) screen.canvas ) + len );
	screen.before = ( ( ( void * ) screen.shown ) + len );
	screen.width = width;
	screen.height = height;
	screen.mode = GUI_NONE;
	speed.kilopixel_us = 0;
	return 0;
}

/** The frame buffer shows what screen.shown holds, except maybe the text */
static int screen_is_ours ( void ) {
	return ( ( screen.fbcon == fbcon_active ) && fbcon_active &&
		 ( fbcon_active->overlay == &gui_overlay ) &&
		 ( screen.mode != GUI_NONE ) );
}

/******************************************************************************
 *
 * Fonts and icons
 *
 ******************************************************************************
 */

/** Unpack the fonts and icons for a scale */
static int assets_load ( const struct gui_pack *pack ) {
	struct deflate *deflate;
	struct deflate_chunk out;
	uint8_t *coverage;
	int rc;

	if ( assets.pack == pack )
		return 0;
	coverage = umalloc ( pack->raw_len );
	deflate = zalloc ( sizeof ( *deflate ) );
	if ( ! ( coverage && deflate ) ) {
		rc = -ENOMEM;
		goto err;
	}
	deflate_init ( deflate, DEFLATE_ZLIB );
	deflate_chunk_init ( &out, coverage, 0, pack->raw_len );
	if ( ( rc = deflate_inflate ( deflate, pack->data, pack->len,
				      &out ) ) != 0 )
		goto err;
	if ( ( ! deflate_finished ( deflate ) ) ||
	     ( out.offset != pack->raw_len ) ) {
		rc = -EINVAL;
		goto err;
	}
	free ( deflate );
	ufree ( assets.coverage );
	assets.coverage = coverage;
	assets.pack = pack;
	return 0;

 err:
	free ( deflate );
	ufree ( coverage );
	return rc;
}

static const struct gui_font * font ( enum gui_font_id id ) {
	return &assets.pack->fonts[id];
}

static const struct gui_glyph * find_glyph ( const struct gui_font *font,
					     char character,
					     unsigned int phase ) {
	if ( ( character < ' ' ) || ( character > '~' ) )
		character = '?';
	return &font->glyphs[ ( ( character - ' ' ) * font->phases ) + phase ];
}

/** Height of capital letters, for centring text */
static int cap_height ( enum gui_font_id id ) {
	return -find_glyph ( font ( id ), 'H', 0 )->top;
}

static int text_width ( enum gui_font_id id, const char *text, size_t len ) {
	const struct gui_font *face = font ( id );
	unsigned int width = 0;

	while ( len-- )
		width += find_glyph ( face, *(text++), 0 )->advance;
	return ( ( width + 32 ) / 64 );
}

static int string_width ( enum gui_font_id id, const char *text ) {
	return text_width ( id, text, strlen ( text ) );
}

/** Draw text, and return where the pen ends */
static int draw_text ( enum gui_font_id id, int x, int baseline,
		       uint32_t colour, const char *text, size_t len ) {
	const struct gui_font *face = font ( id );
	const struct gui_glyph *glyph;
	unsigned int step = ( 64 / face->phases );
	unsigned int pen = ( x * 64 );
	unsigned int position;

	while ( len-- ) {
		/* Nearest position at which glyphs are stored */
		position = ( ( pen + ( step / 2 ) ) / step );
		glyph = find_glyph ( face, *(text++),
				     ( position % face->phases ) );
		draw_coverage ( ( ( int ) ( position / face->phases ) +
				  glyph->left ),
				( baseline + glyph->top ), glyph->width,
				glyph->height,
				( assets.coverage + glyph->offset ), colour );
		pen += glyph->advance;
	}
	return ( ( pen + 32 ) / 64 );
}

/** Draw text that ends at a position, and return where it starts */
static int draw_text_before ( enum gui_font_id id, int right, int baseline,
			      uint32_t colour, const char *text ) {
	size_t len = strlen ( text );
	int x = ( right - text_width ( id, text, len ) );

	draw_text ( id, x, baseline, colour, text, len );
	return x;
}

/** Draw text cut short with dots if it is wider than the given width */
static void draw_text_fitted ( enum gui_font_id id, int x, int baseline,
			       int width, uint32_t colour, const char *text,
			       size_t len ) {
	static const char dots[] = "...";
	int dots_width;

	if ( text_width ( id, text, len ) <= width ) {
		draw_text ( id, x, baseline, colour, text, len );
		return;
	}
	dots_width = text_width ( id, dots, strlen ( dots ) );
	while ( len && ( text_width ( id, text, len ) + dots_width > width ) )
		len--;
	while ( len && ( text[ len - 1 ] == ' ' ) )
		len--;
	x = draw_text ( id, x, baseline, colour, text, len );
	draw_text ( id, x, baseline, colour, dots, strlen ( dots ) );
}

/**
 * Draw text wrapped at spaces to fit the given width
 *
 * @ret lines		Number of lines drawn
 *
 * The last line ends in dots if the text needs more than max_lines.
 */
static int draw_paragraph ( enum gui_font_id id, int x, int baseline,
			    int width, int line_height, int max_lines,
			    uint32_t colour, const char *text, size_t len ) {
	const char *end = ( text + len );
	const char *line = text;
	const char *line_end;
	const char *word_end;
	int lines = 0;

	while ( ( line < end ) && ( lines < max_lines ) ) {
		line_end = line;
		do {
			word_end = ( line_end + ( *line_end == ' ' ) );
			while ( ( word_end < end ) && ( *word_end != ' ' ) )
				word_end++;
			if ( ( line_end != line ) &&
			     ( text_width ( id, line, ( word_end - line ) )
			       > width ) )
				break;
			line_end = word_end;
		} while ( line_end < end );
		if ( ( lines == ( max_lines - 1 ) ) && ( line_end < end ) )
			line_end = end;
		draw_text_fitted ( id, x, baseline, width, colour, line,
				   ( line_end - line ) );
		baseline += line_height;
		lines++;
		line = ( line_end + 1 );
	}
	return lines;
}

/** Find the icon named by the part of the item name before its underscore */
static int find_icon ( const char *item_name ) {
	const char *underscore = strchr ( item_name, '_' );
	size_t len = ( underscore ? ( ( size_t ) ( underscore - item_name ) ) :
		       strlen ( item_name ) );
	unsigned int i;

	for ( i = 0 ; i < ( sizeof ( icons ) / sizeof ( icons[0] ) ) ; i++ ) {
		if ( ( strlen ( icons[i].name ) == len ) &&
		     ( memcmp ( icons[i].name, item_name, len ) == 0 ) )
			return i;
	}
	return -1;
}

static int icon_size ( enum gui_icon_kind kind ) {
	return ( ( kind == ICON_HERO ) ? assets.pack->hero_size :
		 assets.pack->row_size );
}

static void draw_icon ( int index, enum gui_icon_kind kind, int x, int y,
			uint32_t colour ) {
	uint32_t offset;
	int size = icon_size ( kind );

	if ( index < 0 )
		return;
	offset = assets.pack->icons[ ( index * ICON_KINDS ) + kind ];
	if ( offset == ICON_MISSING )
		return;
	draw_coverage ( x, y, size, size, ( assets.coverage + offset ),
			colour );
}

/** Colour of an icon: its logo colour, or one that follows the selection */
static uint32_t icon_colour ( int index, int selected ) {
	if ( ( index >= 0 ) && icons[index].colour )
		return icons[index].colour;
	return ( selected ? COLOUR_ACCENT : COLOUR_MUTED );
}

/******************************************************************************
 *
 * Items
 *
 ******************************************************************************
 */

/** Length of a field, which ends at a tab or at the end of the text */
static size_t field_len ( const char *field ) {
	const char *tab = strchr ( field, '\t' );

	return ( tab ? ( ( size_t ) ( tab - field ) ) : strlen ( field ) );
}

/** The field after this one, or NULL */
static const char * next_field ( const char *field ) {
	const char *tab = strchr ( field, '\t' );

	return ( tab ? ( tab + 1 ) : NULL );
}

/**
 * Check if menu item is a section
 *
 * @v item		Menu item
 * @ret is_tab		Menu item is a section
 */
int menu_gui_is_tab ( const struct dynamic_item *item ) {
	return ( item->name && ( strncmp ( item->name, TAB_PREFIX,
					   strlen ( TAB_PREFIX ) ) == 0 ) );
}

/** Check if this section is the one being shown */
static int is_current_tab ( const struct dynamic_ui *dynui,
			    const struct dynamic_item *item ) {
	return ( menu_gui_is_tab ( item ) &&
		 ( strcmp ( item->text, dynui->title ) == 0 ) );
}

/**
 * Get the section that a key switches to
 *
 * @v dynui		Menu
 * @v key		Key pressed by user
 * @ret item		Section to switch to, or NULL to stay
 */
struct dynamic_item * menu_gui_adjacent_tab ( struct dynamic_ui *dynui,
					      int key ) {
	struct dynamic_item *item;
	struct dynamic_item *previous = NULL;
	int passed_current = 0;

	if ( ( key != KEY_LEFT ) && ( key != KEY_RIGHT ) )
		return NULL;
	list_for_each_entry ( item, &dynui->items, list ) {
		if ( ! menu_gui_is_tab ( item ) )
			continue;
		if ( passed_current )
			return item;
		if ( is_current_tab ( dynui, item ) ) {
			if ( key == KEY_LEFT )
				return previous;
			passed_current = 1;
		}
		previous = item;
	}
	return NULL;
}

static int is_blank ( const struct dynamic_item *item ) {
	const char *text = item->text;

	while ( *text == ' ' )
		text++;
	return ( *text == '\0' );
}

/******************************************************************************
 *
 * Layout
 *
 ******************************************************************************
 */

/** Scale a length given in pixels of a 1024x768 screen */
static int px ( int length ) {
	return ( ( ( length * ( int ) layout.scale ) + 2 ) / 4 );
}

/** The largest scale whose layout fits the screen, or NULL */
static const struct gui_pack * choose_pack ( int width, int height ) {
	const struct gui_pack *pack;
	unsigned int i;
	int min_height;

	for ( i = ( sizeof ( packs ) / sizeof ( packs[0] ) ) ; i-- ; ) {
		pack = packs[i];
		min_height = ( ( pack->scale == 4 ) ? MIN_HEIGHT :
			       MIN_SCALED_HEIGHT );
		if ( ( ( width * 4 ) >= ( MIN_WIDTH * ( int ) pack->scale ) ) &&
		     ( ( height * 4 ) >= ( min_height * ( int ) pack->scale ) ) )
			return pack;
	}
	return NULL;
}

static void layout_compute ( void ) {
	int list_width;
	int content_bottom;

	layout.scale = assets.pack->scale;
	layout.width = ( screen.width - ( 2 * px ( MARGIN ) ) );
	if ( layout.width > px ( CONTENT_MAX_WIDTH ) )
		layout.width = px ( CONTENT_MAX_WIDTH );
	layout.left = ( ( screen.width - layout.width ) / 2 );
	layout.footer_baseline = ( screen.height - px ( FOOTER_FROM_BOTTOM ) );
	content_bottom = ( layout.footer_baseline - px ( CONTENT_BOTTOM_GAP ) );
	list_width = ( ( layout.width * LIST_SHARE_PERCENT ) / 100 );

	layout.list.x = layout.left;
	layout.list.y = px ( LIST_TOP );
	layout.list.width = list_width;
	layout.list.height = ( content_bottom - layout.list.y );

	layout.panel.x = ( layout.left + list_width + px ( COLUMN_GAP ) );
	layout.panel.y = layout.list.y;
	layout.panel.width = ( layout.left + layout.width - layout.panel.x );
	layout.panel.height = layout.list.height;

	layout.picture_height = ( ( layout.panel.width * 9 ) / 16 );
	if ( layout.picture_height > ( ( layout.panel.height * 2 ) / 5 ) )
		layout.picture_height = ( ( layout.panel.height * 2 ) / 5 );

	layout.footer.x = layout.left;
	layout.footer.y = ( layout.footer_baseline - px ( FOOTER_ABOVE ) );
	layout.footer.width = layout.width;
	layout.footer.height = ( px ( FOOTER_ABOVE ) + px ( FOOTER_BELOW ) );
#ifdef MENU_GUI_TIMING
	layout.footer.height += px ( 24 );
#endif

	layout.tabs.x = layout.left;
	layout.tabs.y = px ( TAB_TOP );
	layout.tabs.width = 0;
	layout.tabs.height = px ( TAB_HEIGHT );
}

/** Area of the list including its scroll bar */
static struct gui_rect list_area ( void ) {
	struct gui_rect area = layout.list;

	area.width += ( px ( SCROLLBAR_GAP ) + px ( SCROLLBAR_WIDTH ) );
	return area;
}

/******************************************************************************
 *
 * The menu's content
 *
 ******************************************************************************
 */

static int item_height ( const struct dynamic_item *item ) {
	if ( item->name )
		return px ( ROW_HEIGHT );
	return px ( is_blank ( item ) ? SPACE_HEIGHT : VALUE_HEIGHT );
}

static unsigned int last_named_index ( struct dynamic_ui *dynui ) {
	struct dynamic_item *item;
	unsigned int last = 0;

	list_for_each_entry ( item, &dynui->items, list ) {
		if ( item->name )
			last = item->index;
	}
	return last;
}

/** Width of all sections with this font and padding */
static int tabs_width ( enum gui_font_id id, int padding ) {
	unsigned int i;
	int width = ( 2 * px ( TAB_INSET ) );

	for ( i = 0 ; i < page.tab_count ; i++ ) {
		width += ( string_width ( id, page.tabs[i].item->text ) +
			   ( 2 * padding ) );
	}
	return width;
}

/** Choose the largest text and spacing at which all sections fit */
static void place_tabs ( void ) {
	static const struct {
		enum gui_font_id font;
		int padding;
	} styles[] = {
		{ FONT_ITEM, TAB_PADDING },
		{ FONT_ITEM, TAB_PADDING_TIGHT },
		{ FONT_SMALL, TAB_PADDING_TIGHT },
	};
	unsigned int style;
	unsigned int i;
	int x;

	for ( style = 0 ; style < ( sizeof ( styles ) /
				    sizeof ( styles[0] ) ) ; style++ ) {
		page.tab_font = styles[style].font;
		page.tab_padding = px ( styles[style].padding );
		if ( tabs_width ( page.tab_font, page.tab_padding ) <=
		     layout.width )
			break;
	}
	x = ( layout.tabs.x + px ( TAB_INSET ) );
	for ( i = 0 ; i < page.tab_count ; i++ ) {
		page.tabs[i].x = x;
		page.tabs[i].width =
			( string_width ( page.tab_font,
					 page.tabs[i].item->text ) +
			  ( 2 * page.tab_padding ) );
		x += page.tabs[i].width;
	}
	layout.tabs.width = ( x + px ( TAB_INSET ) - layout.tabs.x );
}

/** Sort the menu's items into sections, rows and the status line */
static int page_build ( struct dynamic_ui *dynui ) {
	struct dynamic_item *item;
	unsigned int last = last_named_index ( dynui );
	unsigned int count = 0;
	int top = 0;

	list_for_each_entry ( item, &dynui->items, list )
		count++;
	free ( page.rows );
	free ( page.tabs );
	memset ( &page, 0, sizeof ( page ) );
	page.rows = malloc ( count * sizeof ( page.rows[0] ) );
	page.tabs = malloc ( count * sizeof ( page.tabs[0] ) );
	if ( ! ( page.rows && page.tabs ) )
		return -ENOMEM;
	page.dynui = dynui;
	page.current_tab = -1;

	list_for_each_entry ( item, &dynui->items, list ) {
		if ( item->index > last ) {
			page.status = item;
		} else if ( menu_gui_is_tab ( item ) ) {
			if ( is_current_tab ( dynui, item ) )
				page.current_tab = page.tab_count;
			page.tabs[ page.tab_count++ ].item = item;
		} else {
			page.rows[page.row_count].item = item;
			page.rows[page.row_count].top = top;
			page.rows[page.row_count].height = item_height ( item );
			top += page.rows[ page.row_count++ ].height;
		}
	}
	page.content_height = top;
	if ( page.tab_count )
		place_tabs();
	return 0;
}

static struct gui_row * find_row ( unsigned int index ) {
	unsigned int i;

	for ( i = 0 ; i < page.row_count ; i++ ) {
		if ( page.rows[i].item->index == index )
			return &page.rows[i];
	}
	return NULL;
}

/** Scroll position that shows a row, moving as little as possible */
static int scroll_to_show ( const struct gui_row *row, int scroll ) {
	int context = px ( SCROLL_CONTEXT );
	int limit = ( page.content_height - layout.list.height );

	if ( limit <= 0 )
		return 0;
	if ( ( row->top - context ) < scroll )
		scroll = ( row->top - context );
	if ( ( row->top + row->height + context ) >
	     ( scroll + layout.list.height ) ) {
		scroll = ( row->top + row->height + context -
			   layout.list.height );
	}
	if ( scroll > limit )
		scroll = limit;
	if ( scroll < 0 )
		scroll = 0;
	return scroll;
}

/******************************************************************************
 *
 * Movement
 *
 ******************************************************************************
 */

/** Ease out: fast at first, slowing down towards the end */
static int motion_at ( const struct gui_motion *motion, unsigned long now ) {
	unsigned long elapsed = ( now - motion->start_us );
	long remaining;
	long progress;

	if ( ( motion->from == motion->to ) ||
	     ( elapsed >= motion->duration_us ) )
		return motion->to;
	remaining = ( 1024 - ( long ) ( ( elapsed * 1024 ) /
					motion->duration_us ) );
	progress = ( 1024 - ( ( ( remaining * remaining ) / 1024 ) *
			      remaining ) / 1024 );
	return ( motion->from +
		 ( int ) ( ( ( motion->to - motion->from ) * progress ) /
			   1024 ) );
}

static int motion_is_moving ( const struct gui_motion *motion,
			      unsigned long now ) {
	return ( motion_at ( motion, now ) != motion->to );
}

/** Move from one value to another, or jump if smoothly is false */
static void motion_set ( struct gui_motion *motion, int from, int to,
			 unsigned long duration_us, int smoothly ) {
	motion->from = ( smoothly ? from : to );
	motion->to = to;
	motion->start_us = clock_us();
	motion->duration_us = duration_us;
}

/** Move on from wherever the value is now */
static void motion_go ( struct gui_motion *motion, int to,
			unsigned long duration_us, int smoothly ) {
	motion_set ( motion, motion_at ( motion, clock_us() ), to,
		     duration_us, smoothly );
}

/** Check that an area can be redrawn within a frame's budget */
static int may_animate ( const struct gui_rect *area ) {
	unsigned long kilopixels;

	if ( ! ( speed.motion && speed.kilopixel_us ) )
		return 0;
	kilopixels = ( ( area->width * area->height ) / 1000 );
	return ( ( kilopixels * speed.kilopixel_us ) <= FRAME_BUDGET_US );
}

/** Note an area to redraw at the next frame */
static void damage ( const struct gui_rect *area ) {
	unsigned int i;

	if ( rect_is_empty ( area ) )
		return;
	for ( i = 0 ; i < view.damage_count ; i++ ) {
		if ( rect_overlaps ( &view.damage[i], area ) ) {
			rect_join ( &view.damage[i], area );
			return;
		}
	}
	if ( view.damage_count == MAX_DAMAGE ) {
		rect_join ( &view.damage[ MAX_DAMAGE - 1 ], area );
		return;
	}
	view.damage[ view.damage_count++ ] = *area;
}

/** Fade an area from what the screen shows now to what is drawn next */
static void fade_start ( const struct gui_rect *area,
			 unsigned long duration_us ) {
	if ( ! may_animate ( area ) ) {
		damage ( area );
		return;
	}
	if ( view.fade.active ) {
		rect_join ( &view.fade.area, area );
	} else {
		view.fade.area = *area;
	}
	keep_before ( &view.fade.area );
	view.fade.start_us = clock_us();
	view.fade.duration_us = duration_us;
	view.fade.active = 1;
}

/** Share of the new content in a fade, from 0 to 256 */
static unsigned int fade_alpha ( unsigned long now ) {
	unsigned long elapsed = ( now - view.fade.start_us );

	if ( elapsed >= view.fade.duration_us )
		return 256;
	return ( ( elapsed * 256 ) / view.fade.duration_us );
}

/******************************************************************************
 *
 * Pictures
 *
 ******************************************************************************
 */

static void picture_download_closed ( struct gui_download *job, int rc ) {
	intf_restart ( &job->job, rc );
	job->done = 1;
	job->rc = rc;
}

static struct interface_operation picture_download_operations[] = {
	INTF_OP ( intf_close, struct gui_download *, picture_download_closed ),
};

static struct interface_descriptor picture_download_desc =
	INTF_DESC ( struct gui_download, job, picture_download_operations );

/** The address of an item's picture, or NULL; free it after use */
static char * picture_url ( const struct dynamic_item *item ) {
	char setting[ 16 + strlen ( item->name ) ];
	char *url;

	snprintf ( setting, sizeof ( setting ), "${picture.%s}", item->name );
	url = expand_settings ( setting );
	if ( url && ( ! url[0] ) ) {
		free ( url );
		url = NULL;
	}
	return url;
}

static struct gui_picture * find_picture ( const char *url ) {
	unsigned int i;

	for ( i = 0 ; i < PICTURE_CACHE ; i++ ) {
		if ( pictures[i].url && ( strcmp ( pictures[i].url, url ) == 0 ) )
			return &pictures[i];
	}
	return NULL;
}

/**
 * Get an empty place for a picture
 *
 * @v url		Address of the picture
 * @ret picture		Its place, without pixels yet, or NULL
 *
 * The picture's old place is reused; otherwise the one used longest ago.
 */
static struct gui_picture * picture_slot ( const char *url ) {
	struct gui_picture *picture = find_picture ( url );
	unsigned int i;

	if ( ! picture ) {
		picture = &pictures[0];
		for ( i = 1 ; i < PICTURE_CACHE ; i++ ) {
			if ( pictures[i].used < picture->used )
				picture = &pictures[i];
		}
	}
	free ( picture->url );
	ufree ( picture->pixels );
	memset ( picture, 0, sizeof ( *picture ) );
	picture->url = strdup ( url );
	picture->used = ++picture_clock;
	return ( picture->url ? picture : NULL );
}

static unsigned long read_be32 ( const uint8_t *bytes ) {
	return ( ( ( unsigned long ) bytes[0] << 24 ) |
		 ( ( unsigned long ) bytes[1] << 16 ) |
		 ( ( unsigned long ) bytes[2] << 8 ) | bytes[3] );
}

/** Check that an image is a PNG file of a size worth unpacking */
static int picture_check ( struct image *image ) {
	static const uint8_t signature[] = {
		0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n',
		0, 0, 0, 13, 'I', 'H', 'D', 'R',
	};
	const uint8_t *data = image->data;
	unsigned long width;
	unsigned long height;

	if ( ( image->len < 24 ) ||
	     ( memcmp ( data, signature, sizeof ( signature ) ) != 0 ) )
		return -ENOTSUP;
	width = read_be32 ( data + 16 );
	height = read_be32 ( data + 20 );
	if ( ( width == 0 ) || ( height == 0 ) ||
	     ( width > PICTURE_MAX_SIDE ) || ( height > PICTURE_MAX_SIDE ) )
		return -ERANGE;
	return 0;
}

/**
 * Scale a picture down or up to cover an area, cutting off what is left over
 *
 * Each pixel is the average of the source pixels whose centres it covers,
 * or the nearest source pixel if it covers none.
 */
static void picture_cover ( struct pixel_buffer *source, uint32_t *pixels,
			    int width, int height ) {
	unsigned long step;
	unsigned long origin_x;
	unsigned long origin_y;
	unsigned long sums[3];
	unsigned long count;
	unsigned long from_x;
	unsigned long to_x;
	unsigned long from_y;
	unsigned long to_y;
	unsigned long sx;
	unsigned long sy;
	uint32_t colour;
	int x;
	int y;

	/* Source pixels per target pixel, in 1/256 */
	if ( ( ( unsigned long ) source->width * height ) >
	     ( ( unsigned long ) source->height * width ) ) {
		step = ( ( source->height * 256UL ) / height );
	} else {
		step = ( ( source->width * 256UL ) / width );
	}
	origin_x = ( ( ( source->width * 256UL ) - ( step * width ) ) / 2 );
	origin_y = ( ( ( source->height * 256UL ) - ( step * height ) ) / 2 );

	for ( y = 0 ; y < height ; y++ ) {
		from_y = ( ( origin_y + ( y * step ) + 128 ) / 256 );
		to_y = ( ( origin_y + ( ( y + 1 ) * step ) + 128 ) / 256 );
		if ( to_y <= from_y )
			to_y = ( from_y + 1 );
		if ( to_y > source->height )
			to_y = source->height;
		for ( x = 0 ; x < width ; x++ ) {
			from_x = ( ( origin_x + ( x * step ) + 128 ) / 256 );
			to_x = ( ( origin_x + ( ( x + 1 ) * step ) + 128 ) /
				 256 );
			if ( to_x <= from_x )
				to_x = ( from_x + 1 );
			if ( to_x > source->width )
				to_x = source->width;
			sums[0] = sums[1] = sums[2] = count = 0;
			for ( sy = from_y ; sy < to_y ; sy++ ) {
				for ( sx = from_x ; sx < to_x ; sx++ ) {
					colour = source->data[ ( sy *
							source->width ) + sx ];
					sums[0] += ( ( colour >> 16 ) & 0xff );
					sums[1] += ( ( colour >> 8 ) & 0xff );
					sums[2] += ( colour & 0xff );
					count++;
				}
			}
			if ( ! count )
				count = 1;
			*(pixels++) = ( ( ( sums[0] / count ) << 16 ) |
					( ( sums[1] / count ) << 8 ) |
					( sums[2] / count ) );
		}
	}
}

/** Turn a downloaded image into a picture of the panel's size */
static int picture_unpack ( struct image *image,
			    struct gui_picture *picture ) {
	struct pixel_buffer *pixbuf;
	struct image_type *type;
	int width = layout.panel.width;
	int height = layout.picture_height;
	int rc;

	if ( ( rc = picture_check ( image ) ) != 0 )
		return rc;
	for_each_table_entry ( type, IMAGE_TYPES ) {
		if ( type->pixbuf && ( type->probe ( image ) == 0 ) ) {
			image->type = type;
			break;
		}
	}
	if ( ( rc = image_pixbuf ( image, &pixbuf ) ) != 0 )
		return rc;
	picture->pixels = umalloc ( width * height * sizeof ( uint32_t ) );
	if ( picture->pixels ) {
		picture_cover ( pixbuf, picture->pixels, width, height );
		picture->width = width;
		picture->height = height;
	} else {
		rc = -ENOMEM;
	}
	pixbuf_put ( pixbuf );
	return rc;
}

static void picture_download_end ( void ) {
	intf_restart ( &download.job, -ECANCELED );
	if ( download.image )
		image_put ( download.image );
	free ( download.url );
	memset ( &download, 0, sizeof ( download ) );
}

static void picture_download_start ( char *url ) {
	struct uri *uri;
	struct uri *resolved;
	int rc;

	intf_init ( &download.job, &picture_download_desc, NULL );
	download.url = url;
	download.start_us = clock_us();
	uri = parse_uri ( url );
	resolved = ( uri ? resolve_uri ( cwuri, uri ) : NULL );
	download.image = ( resolved ? alloc_image ( resolved ) : NULL );
	uri_put ( resolved );
	uri_put ( uri );
	if ( ! download.image ) {
		rc = -ENOMEM;
	} else {
		rc = create_downloader ( &download.job, download.image );
	}
	if ( rc != 0 ) {
		picture_slot ( url );
		picture_download_end();
	}
}

/** Address of the selected item's picture, or NULL */
static char *selected_picture;

/** The selected item's picture, if it is ready to show */
static struct gui_picture * current_picture ( void ) {
	struct gui_picture *picture;

	if ( ! selected_picture )
		return NULL;
	picture = find_picture ( selected_picture );
	if ( ! ( picture && picture->pixels &&
		 ( picture->width == layout.panel.width ) &&
		 ( picture->height == layout.picture_height ) ) )
		return NULL;
	picture->used = ++picture_clock;
	return picture;
}

/** Start downloading the selected item's picture, unless it is known */
static void picture_request ( void ) {
	struct gui_picture *picture;
	char *url;

	if ( download.url || ! selected_picture )
		return;
	picture = find_picture ( selected_picture );
	if ( picture && ( ( picture->width == layout.panel.width ) ||
			  ! picture->pixels ) )
		return;
	url = strdup ( selected_picture );
	if ( url )
		picture_download_start ( url );
}

/** Look up the selected item's picture, and fetch it if needed */
static void picture_select ( void ) {
	struct dynamic_item *item = dynui_item ( page.dynui, view.current );

	free ( selected_picture );
	selected_picture = ( ( item && item->name ) ? picture_url ( item ) :
			     NULL );
	picture_request();
}

/** Check on the download, and show the picture once it is ready */
static void picture_poll ( void ) {
	struct gui_picture *picture;
	struct job_progress progress;

	if ( ! download.url )
		return;
	if ( ! download.done ) {
		memset ( &progress, 0, sizeof ( progress ) );
		job_progress ( &download.job, &progress );
		if ( ( progress.total > PICTURE_MAX_BYTES ) ||
		     ( progress.completed > PICTURE_MAX_BYTES ) ||
		     ( ( clock_us() - download.start_us ) >
		       PICTURE_TIMEOUT_US ) ) {
			picture_slot ( download.url );
			picture_download_end();
			picture_request();
		}
		return;
	}
	picture = picture_slot ( download.url );
	if ( picture && ( download.rc == 0 ) &&
	     ( picture_unpack ( download.image, picture ) != 0 ) ) {
		ufree ( picture->pixels );
		picture->pixels = NULL;
	}
	if ( picture && picture->pixels && selected_picture &&
	     ( strcmp ( selected_picture, download.url ) == 0 ) )
		fade_start ( &layout.panel, PICTURE_FADE_US );
	picture_download_end();
	picture_request();
}

/******************************************************************************
 *
 * Drawing the menu
 *
 ******************************************************************************
 */

/** Make the clipping area smaller for a while; restore it with the result */
static int clip_within ( const struct gui_rect *area,
			 struct gui_rect *saved ) {
	*saved = clip;
	return rect_clip ( &clip, area );
}

static void draw_tab_labels ( uint32_t colour ) {
	const struct gui_tab *tab;
	int baseline = ( layout.tabs.y + ( ( layout.tabs.height +
					     cap_height ( page.tab_font ) ) /
					   2 ) );
	unsigned int i;

	for ( i = 0 ; i < page.tab_count ; i++ ) {
		tab = &page.tabs[i];
		draw_text ( page.tab_font, ( tab->x + page.tab_padding ),
			    baseline, colour, tab->item->text,
			    strlen ( tab->item->text ) );
	}
}

/**
 * Draw the sections: labels in a track, and a pill under the current one
 *
 * The pill glides between sections, and labels change colour exactly
 * where its edge passes.
 */
static void draw_tabs ( void ) {
	struct gui_rect pill;
	struct gui_rect saved;
	int inset = px ( TAB_INSET );

	if ( ! rect_overlaps ( &layout.tabs, &clip ) )
		return;
	draw_rounded_box ( layout.tabs.x, layout.tabs.y, layout.tabs.width,
			   layout.tabs.height, ( layout.tabs.height / 2 ),
			   COLOUR_PANEL );
	draw_tab_labels ( COLOUR_MUTED );
	if ( page.current_tab < 0 )
		return;
	pill.x = view.drawn_pill_x;
	pill.y = ( layout.tabs.y + inset );
	pill.width = view.drawn_pill_width;
	pill.height = ( layout.tabs.height - ( 2 * inset ) );
	if ( clip_within ( &pill, &saved ) ) {
		draw_rounded_box ( pill.x, pill.y, pill.width, pill.height,
				   ( pill.height / 2 ), COLOUR_ACCENT );
		draw_tab_labels ( COLOUR_BACKGROUND );
	}
	clip = saved;
}

static void draw_header ( void ) {
	const char *title = page.dynui->title;

	if ( page.tab_count ) {
		draw_tabs();
		return;
	}
	draw_text_fitted ( FONT_TITLE, ( layout.left + px ( TITLE_INDENT ) ),
			   px ( TITLE_BASELINE ), layout.width, COLOUR_TEXT,
			   title, strlen ( title ) );
}

static void draw_keycap ( int right, int middle, char key, int selected ) {
	int size = px ( KEYCAP_SIZE );
	int x = ( right - size );
	int y = ( middle - ( size / 2 ) );
	int width = text_width ( FONT_SMALL, &key, 1 );

	draw_rounded_box ( x, y, size, size, px ( KEYCAP_RADIUS ),
			   ( selected ? COLOUR_LINE : COLOUR_PANEL ) );
	draw_text ( FONT_SMALL, ( x + ( ( size - width ) / 2 ) ),
		    ( y + ( ( size + cap_height ( FONT_SMALL ) ) / 2 ) ),
		    ( selected ? COLOUR_TEXT : COLOUR_MUTED ), &key, 1 );
}

static void draw_choice_row ( const struct gui_row *row, int y,
			      int selected ) {
	const struct dynamic_item *item = row->item;
	int icon = find_icon ( item->name );
	int x = ( layout.list.x + px ( ROW_PADDING ) );
	int right = ( layout.list.x + layout.list.width - px ( ROW_PADDING ) );
	int middle = ( y + ( row->height / 2 ) );
	int size = icon_size ( ICON_ROW );

	draw_icon ( icon, ICON_ROW, x, ( middle - ( size / 2 ) ),
		    icon_colour ( icon, selected ) );
	x += ( size + px ( ROW_GAP ) );
	/* Only keys that have a printable name get a keycap */
	if ( ( item->shortcut > ' ' ) && ( item->shortcut <= '~' ) ) {
		draw_keycap ( right, middle, item->shortcut, selected );
		right -= ( px ( KEYCAP_SIZE ) + px ( ROW_GAP ) );
	}
	draw_text_fitted ( FONT_ITEM, x,
			   ( middle + ( cap_height ( FONT_ITEM ) / 2 ) ),
			   ( right - x ), COLOUR_TEXT, item->text,
			   field_len ( item->text ) );
}

static void draw_value_row ( const struct gui_row *row, int y ) {
	const char *text = row->item->text;
	const char *value = next_field ( text );
	int x = ( layout.list.x + px ( ROW_PADDING ) );
	int value_x = ( layout.list.x + px ( VALUE_X ) );
	int right = ( layout.list.x + layout.list.width - px ( ROW_PADDING ) );
	int baseline = ( y + ( ( row->height + cap_height ( FONT_BODY ) ) /
			       2 ) );

	draw_text_fitted ( FONT_BODY, x, baseline,
			   ( ( value ? value_x : right ) - x - px ( 8 ) ),
			   COLOUR_MUTED, text, field_len ( text ) );
	if ( value ) {
		draw_text_fitted ( FONT_BODY, value_x, baseline,
				   ( right - value_x ), COLOUR_TEXT, value,
				   field_len ( value ) );
	}
}

static unsigned int fade_out_top ( int row, int height ) {
	return ( ( ( height - row ) * 256 ) / height );
}

static unsigned int fade_out_bottom ( int row, int height ) {
	return ( ( ( row + 1 ) * 256 ) / height );
}

static void draw_scrollbar ( int scroll ) {
	int track = layout.list.height;
	int thumb = ( ( track * track ) / page.content_height );
	int travel;
	int y;

	if ( thumb < px ( SCROLLBAR_MIN ) )
		thumb = px ( SCROLLBAR_MIN );
	travel = ( page.content_height - layout.list.height );
	y = ( layout.list.y + ( ( ( track - thumb ) * scroll ) / travel ) );
	draw_rounded_box ( ( layout.list.x + layout.list.width +
			     px ( SCROLLBAR_GAP ) ), y,
			   px ( SCROLLBAR_WIDTH ), thumb,
			   ( px ( SCROLLBAR_WIDTH ) / 2 ), COLOUR_CONTROL );
}

/** Draw the list: highlight, rows, and fading edges where it scrolls */
static void draw_list ( void ) {
	const struct gui_row *row;
	const struct gui_row *selected = find_row ( view.current );
	struct gui_rect saved;
	int scroll = view.drawn_scroll;
	int edge = px ( EDGE_FADE );
	unsigned int i;
	int y;

	if ( ! clip_within ( &layout.list, &saved ) ) {
		clip = saved;
		return;
	}
	if ( selected && selected->item->name ) {
		draw_rounded_box ( layout.list.x, ( layout.list.y +
						    view.drawn_highlight -
						    scroll ),
				   layout.list.width, selected->height,
				   px ( ROW_RADIUS ), COLOUR_SELECTED );
	}
	for ( i = 0 ; i < page.row_count ; i++ ) {
		row = &page.rows[i];
		y = ( layout.list.y + row->top - scroll );
		if ( ( ( y + row->height ) <= clip.y ) ||
		     ( y >= ( clip.y + clip.height ) ) )
			continue;
		if ( row->item->name ) {
			draw_choice_row ( row, y, ( row == selected ) );
		} else if ( ! is_blank ( row->item ) ) {
			draw_value_row ( row, y );
		}
	}
	if ( scroll > 0 ) {
		shade_rows ( layout.list.x, layout.list.y, layout.list.width,
			     edge, COLOUR_BACKGROUND, fade_out_top );
	}
	if ( ( scroll + layout.list.height ) < page.content_height ) {
		shade_rows ( layout.list.x,
			     ( layout.list.y + layout.list.height - edge ),
			     layout.list.width, edge, COLOUR_BACKGROUND,
			     fade_out_bottom );
	}
	clip = saved;
	if ( page.content_height > layout.list.height )
		draw_scrollbar ( scroll );
}

static uint32_t cover_colour;
static int cover_height;

/** The cover's colour: the icon's colour over the panel, fading downwards */
static uint32_t cover_row ( int row ) {
	return mix ( COLOUR_PANEL, cover_colour,
		     ( COVER_TINT_BOTTOM +
		       ( ( ( cover_height - row ) *
			   ( COVER_TINT_TOP - COVER_TINT_BOTTOM ) ) /
			 cover_height ) ) );
}

/**
 * Draw the cover at the top of the panel: the icon, large, on its colour
 *
 * @v icon		Icon
 * @v height		Height of the cover
 */
static void draw_cover ( int icon, int height ) {
	struct gui_rect cover = { layout.panel.x, layout.panel.y,
				  layout.panel.width, height };
	int size = icon_size ( ICON_HERO );

	cover_colour = icon_colour ( icon, 1 );
	cover_height = height;
	draw_shaded_box ( &cover, px ( PANEL_RADIUS ), 1, cover_row );
	draw_icon ( icon, ICON_HERO, ( cover.x + ( ( cover.width - size ) / 2 ) ),
		    ( cover.y + ( ( height - size ) / 2 ) ), cover_colour );
}

/** Draw a picture over the top of the panel, rounding its top corners */
static void draw_picture ( const struct gui_picture *picture, int height ) {
	struct gui_rect rect = { layout.panel.x, layout.panel.y,
				 picture->width, height };
	int radius = px ( PANEL_RADIUS );
	const uint32_t *source;
	uint32_t *pixel;
	int dx;
	int dy;
	int x;
	int y;

	if ( ! rect_clip ( &rect, &clip ) )
		return;
	/* A shorter cover shows the middle of the picture */
	for ( y = rect.y ; y < ( rect.y + rect.height ) ; y++ ) {
		source = &picture->pixels[ ( ( y - layout.panel.y +
					       ( ( picture->height - height ) /
						 2 ) ) *
					     picture->width ) +
					   ( rect.x - layout.panel.x ) ];
		pixel = canvas_pixel ( rect.x, y );
		dy = ( ( ( y - layout.panel.y ) < radius ) ?
		       ( radius - 1 - ( y - layout.panel.y ) ) : -1 );
		for ( x = rect.x ; x < ( rect.x + rect.width ) ;
		      x++, pixel++, source++ ) {
			dx = ( ( dy < 0 ) ? -1 :
			       corner_distance ( ( x - layout.panel.x ),
						 picture->width, radius ) );
			*pixel = ( ( dx < 0 ) ? *source :
				   mix ( *pixel, *source,
					 coverage_alpha (
						corner_coverage ( dx, dy,
								  radius ) ) ) );
		}
	}
}

/** Height of the facts, and their number */
static int facts_height ( const char *facts ) {
	const char *field;
	const char *value;
	int height = 0;

	for ( field = facts ; field ; field = next_field ( value ) ) {
		value = next_field ( field );
		if ( ! value )
			break;
		height += px ( field_len ( value ) ? FACT_HEIGHT :
			       FACT_HEADING_HEIGHT );
	}
	return height;
}

/** Copy part of a string, cut to fit; iPXE's printf has no "%.*s" */
static void copy_text ( char *buf, size_t size, const char *text,
			size_t len ) {
	if ( len >= size )
		len = ( size - 1 );
	memcpy ( buf, text, len );
	buf[len] = '\0';
}

/** Draw a heading in capitals */
static void draw_heading ( int x, int baseline, uint32_t colour,
			   const char *text, size_t len ) {
	char capitals[48];
	size_t i;

	if ( len > sizeof ( capitals ) )
		len = sizeof ( capitals );
	for ( i = 0 ; i < len ; i++ ) {
		capitals[i] = text[i];
		if ( ( capitals[i] >= 'a' ) && ( capitals[i] <= 'z' ) )
			capitals[i] -= ( 'a' - 'A' );
	}
	draw_text ( FONT_SMALL, x, baseline, colour, capitals, len );
}

/** Draw pairs of fact name and value, and headings, from a given top */
static void draw_facts ( const char *facts, int top ) {
	const char *field;
	const char *value;
	int x = ( layout.panel.x + px ( PANEL_PADDING ) );
	int width = ( layout.panel.width - ( 2 * px ( PANEL_PADDING ) ) );
	int value_x = ( x + px ( FACT_X ) );
	int height;

	fill_rect ( x, ( top - px ( FACT_RULE_GAP ) ), width, 1, COLOUR_LINE );
	for ( field = facts ; field ; field = next_field ( value ) ) {
		value = next_field ( field );
		if ( ! value )
			break;
		if ( ! field_len ( value ) ) {
			height = px ( FACT_HEADING_HEIGHT );
			draw_heading ( x, ( top + height - px ( 10 ) ),
				       COLOUR_MUTED, field,
				       field_len ( field ) );
		} else {
			height = px ( FACT_HEIGHT );
			draw_text_fitted ( FONT_BODY, x, ( top + px ( 24 ) ),
					   ( px ( FACT_X ) - px ( 8 ) ),
					   COLOUR_MUTED, field,
					   field_len ( field ) );
			draw_text_fitted ( FONT_BODY, value_x,
					   ( top + px ( 24 ) ),
					   ( x + width - value_x ),
					   COLOUR_TEXT, value,
					   field_len ( value ) );
		}
		top += height;
	}
}

/**
 * Height left for the cover, once the text and the facts have room
 *
 * @v facts_size	Height of the facts
 * @ret height		Height of the cover, or 0 for none
 */
static int cover_space ( int facts_size ) {
	int text = ( px ( TITLE_GAP ) + px ( DESCRIPTION_GAP ) +
		     ( 2 * px ( LINE_HEIGHT ) ) + px ( FACT_RULE_GAP ) +
		     px ( PANEL_PADDING ) + facts_size );
	int height = ( layout.panel.height - text );

	if ( height > layout.picture_height )
		height = layout.picture_height;
	return ( ( height >= px ( COVER_MIN ) ) ? height : 0 );
}

/**
 * Draw the side panel's content for a choice
 *
 * At its top is a cover: the choice's picture or, until that arrives, its
 * icon in large on the icon's colour. Then its name, its description, and
 * at the bottom its facts. When the facts need the room, the cover goes
 * and a small icon stands beside the name.
 */
static void draw_panel_content ( struct dynamic_item *item,
				 const char *description ) {
	const struct gui_rect *panel = &layout.panel;
	const struct gui_picture *picture;
	const char *facts;
	int padding = px ( PANEL_PADDING );
	int width = ( panel->width - ( 2 * padding ) );
	int x = ( panel->x + padding );
	int facts_size;
	int cover;
	int icon;
	int title_x = x;
	int baseline;
	int facts_top;
	int lines;

	icon = find_icon ( item->name );
	facts = next_field ( description );
	facts_size = ( facts ? facts_height ( facts ) : 0 );
	cover = cover_space ( facts_size );
	picture = ( cover ? current_picture() : NULL );
	draw_rounded_box ( panel->x, panel->y, panel->width, panel->height,
			   px ( PANEL_RADIUS ), COLOUR_PANEL );
	if ( picture ) {
		draw_picture ( picture, cover );
	} else if ( cover ) {
		draw_cover ( icon, cover );
	}
	if ( cover ) {
		baseline = ( panel->y + cover + px ( TITLE_GAP ) );
	} else {
		baseline = ( panel->y + padding + cap_height ( FONT_HEADING ) );
	}
	if ( ( picture || ! cover ) && ( icon >= 0 ) ) {
		draw_icon ( icon, ICON_ROW, x,
			    ( baseline - ( ( cap_height ( FONT_HEADING ) +
					     icon_size ( ICON_ROW ) ) / 2 ) ),
			    icon_colour ( icon, 1 ) );
		title_x += ( icon_size ( ICON_ROW ) + px ( 12 ) );
	}
	draw_text_fitted ( FONT_HEADING, title_x, baseline,
			   ( x + width - title_x ), COLOUR_TEXT, item->text,
			   field_len ( item->text ) );

	facts_top = ( panel->y + panel->height - padding - facts_size );
	/* Facts that do not fit start under the name, and the panel cuts them */
	if ( facts_top < ( baseline + px ( DESCRIPTION_GAP ) ) )
		facts_top = ( baseline + px ( DESCRIPTION_GAP ) );
	baseline += px ( DESCRIPTION_GAP );
	lines = ( ( facts_top - px ( FACT_RULE_GAP ) - px ( 8 ) - baseline +
		    px ( LINE_HEIGHT ) ) / px ( LINE_HEIGHT ) );
	if ( lines > 0 ) {
		draw_paragraph ( FONT_BODY, x, baseline, width,
				 px ( LINE_HEIGHT ), lines, COLOUR_MUTED,
				 description, field_len ( description ) );
	}
	if ( facts_size )
		draw_facts ( facts, facts_top );
}

/** Draw the side panel for the selected choice, if it has a description */
static void draw_panel ( void ) {
	struct dynamic_item *item = dynui_item ( page.dynui, view.current );
	const char *description;
	struct gui_rect saved;

	if ( ! ( item && item->name &&
		 ( description = next_field ( item->text ) ) ) )
		return;
	if ( clip_within ( &layout.panel, &saved ) )
		draw_panel_content ( item, description );
	clip = saved;
}

/** Draw the status line: fields separated by dots */
static void draw_status ( const char *status ) {
	const char *field;
	int x = ( layout.left + px ( TITLE_INDENT ) );
	int baseline = layout.footer_baseline;
	int dot = px ( STATUS_DOT );
	int gap = ( px ( FOOTER_GAP ) / 2 );

	for ( field = status ; field ; field = next_field ( field ) ) {
		if ( ! field_len ( field ) )
			continue;
		if ( field != status ) {
			draw_rounded_box ( ( x + gap - ( dot / 2 ) ),
					   ( baseline - ( cap_height (
						FONT_SMALL ) / 2 ) -
					     ( dot / 2 ) ), dot, dot,
					   ( dot / 2 ), COLOUR_CONTROL );
			x += ( 2 * gap );
		}
		x = draw_text ( FONT_SMALL, x, baseline,
				( ( field == status ) ? COLOUR_TEXT :
				  COLOUR_MUTED ), field, field_len ( field ) );
	}
}

/** Draw a key icon ending at the given position, and return where it starts */
static int draw_key_before ( int right, const char *icon_name ) {
	int size = icon_size ( ICON_ROW );
	int x = ( right - size );

	draw_icon ( find_icon ( icon_name ), ICON_ROW, x,
		    ( layout.footer_baseline - ( ( size +
						   cap_height ( FONT_SMALL ) ) /
						 2 ) ),
		    COLOUR_TEXT );
	return x;
}

static void draw_key_hints ( void ) {
	int baseline = layout.footer_baseline;
	int x = ( layout.left + layout.width );
	int gap = px ( FOOTER_GAP );
	int key_gap = px ( KEY_GAP );

	x = draw_text_before ( FONT_SMALL, x, baseline, COLOUR_MUTED, "start" );
	x = draw_text_before ( FONT_SMALL, ( x - key_gap ), baseline,
			       COLOUR_TEXT, "Enter" );
	x = draw_text_before ( FONT_SMALL, ( x - gap ), baseline,
			       COLOUR_MUTED, "choose" );
	x = draw_key_before ( ( x - key_gap ), "updown" );
	if ( page.tab_count ) {
		x = draw_text_before ( FONT_SMALL, ( x - gap ), baseline,
				       COLOUR_MUTED, "section" );
		draw_key_before ( ( x - key_gap ), "leftright" );
	} else {
		x = draw_text_before ( FONT_SMALL, ( x - gap ), baseline,
				       COLOUR_MUTED, "back" );
		draw_text_before ( FONT_SMALL, ( x - key_gap ), baseline,
				   COLOUR_TEXT, "Esc" );
	}
}

/** Seconds left in the countdown, and the width of its bar */
static unsigned long countdown_seconds ( unsigned long now, int *bar ) {
	unsigned long left = ( ( view.deadline_us > now ) ?
			       ( view.deadline_us - now ) : 0 );

	*bar = ( ( view.countdown_us ) ?
		 ( int ) ( ( ( left / 1000 ) * px ( COUNTDOWN_BAR ) ) /
			   ( view.countdown_us / 1000 ) ) : 0 );
	return ( ( left + 999999 ) / 1000000 );
}

/** Draw the countdown: how long until the selection starts by itself */
static void draw_countdown ( void ) {
	char message[32];
	int baseline = layout.footer_baseline;
	int x = ( layout.left + layout.width );
	int width = px ( COUNTDOWN_BAR );
	int height = px ( COUNTDOWN_BAR_HEIGHT );
	int y = ( baseline - ( cap_height ( FONT_SMALL ) / 2 ) -
		  ( height / 2 ) );

	x = draw_text_before ( FONT_SMALL, x, baseline, COLOUR_MUTED,
			       "Any key stops it" );
	x -= ( px ( FOOTER_GAP ) + width );
	draw_rounded_box ( x, y, width, height, ( height / 2 ), COLOUR_LINE );
	if ( view.drawn_bar > 0 ) {
		draw_rounded_box ( ( x + width - view.drawn_bar ), y,
				   view.drawn_bar, height, ( height / 2 ),
				   COLOUR_ACCENT );
	}
	snprintf ( message, sizeof ( message ), "Starts in %ld s",
		   view.drawn_seconds );
	draw_text_before ( FONT_SMALL, ( x - px ( FOOTER_GAP ) ), baseline,
			   COLOUR_TEXT, message );
}

#ifdef MENU_GUI_TIMING
/** Show measured drawing times, for tuning */
static void draw_timing ( void ) {
	char message[128];

	snprintf ( message, sizeof ( message ), "%dx%d: draw %ld us, copy "
		   "%ld us, slowest frame %ld us writing up to %ld pixels, "
		   "motion %s", screen.width, screen.height, speed.render_us,
		   speed.copy_us, speed.slowest_frame_us, speed.most_written,
		   ( speed.motion ? "on" : "off" ) );
	draw_text ( FONT_SMALL, ( layout.left + px ( TITLE_INDENT ) ),
		    ( layout.footer_baseline + px ( 26 ) ), COLOUR_MUTED,
		    message, strlen ( message ) );
}
#endif

static void draw_footer ( void ) {
	if ( ! rect_overlaps ( &layout.footer, &clip ) )
		return;
	if ( page.status )
		draw_status ( page.status->text );
	if ( view.deadline_us ) {
		draw_countdown();
	} else {
		draw_key_hints();
	}
#ifdef MENU_GUI_TIMING
	draw_timing();
#endif
}

/** Draw everything of the menu that falls within an area */
static void draw_menu_area ( const struct gui_rect *area ) {
	unsigned long now = clock_us();
	struct gui_rect limit = whole_screen();

	clip = *area;
	if ( ! rect_clip ( &clip, &limit ) )
		return;
	fill_rect ( clip.x, clip.y, clip.width, clip.height,
		    COLOUR_BACKGROUND );
	draw_header();
	draw_list();
	draw_panel();
	draw_footer();
	if ( view.fade.active )
		fade_from_before ( &view.fade.area, fade_alpha ( now ) );
}

/******************************************************************************
 *
 * Frames
 *
 ******************************************************************************
 */

static int countdown_is_moving ( void ) {
	return ( view.deadline_us && speed.motion );
}

static int is_busy ( void ) {
	unsigned long now = clock_us();

	return ( motion_is_moving ( &view.highlight, now ) ||
		 motion_is_moving ( &view.scroll, now ) ||
		 motion_is_moving ( &view.pill_x_motion, now ) ||
		 motion_is_moving ( &view.pill_width_motion, now ) ||
		 view.fade.active || countdown_is_moving() ||
		 download.url );
}

/** Where the highlight is drawn, on screen */
static struct gui_rect highlight_area ( int highlight, int scroll ) {
	const struct gui_row *row = find_row ( view.current );
	struct gui_rect area = { layout.list.x,
				 ( layout.list.y + highlight - scroll ),
				 layout.list.width, px ( ROW_HEIGHT ) };

	if ( row )
		area.height = row->height;
	return area;
}

/** Note what moved since the last frame */
static void damage_movement ( unsigned long now ) {
	int highlight = motion_at ( &view.highlight, now );
	int scroll = motion_at ( &view.scroll, now );
	int pill_x = motion_at ( &view.pill_x_motion, now );
	int pill_width = motion_at ( &view.pill_width_motion, now );
	struct gui_rect area;
	struct gui_rect next;
	int bar;
	unsigned long seconds;

	if ( scroll != view.drawn_scroll ) {
		area = list_area();
		damage ( &area );
	} else if ( highlight != view.drawn_highlight ) {
		area = highlight_area ( view.drawn_highlight, scroll );
		next = highlight_area ( highlight, scroll );
		rect_join ( &area, &next );
		damage ( &area );
	}
	if ( ( pill_x != view.drawn_pill_x ) ||
	     ( pill_width != view.drawn_pill_width ) )
		damage ( &layout.tabs );
	if ( view.fade.active )
		damage ( &view.fade.area );
	if ( view.deadline_us ) {
		seconds = countdown_seconds ( now, &bar );
		if ( ( seconds != view.drawn_seconds ) ||
		     ( bar != view.drawn_bar ) ) {
			view.drawn_seconds = seconds;
			view.drawn_bar = bar;
			damage ( &layout.footer );
		}
	}
	view.drawn_highlight = highlight;
	view.drawn_scroll = scroll;
	view.drawn_pill_x = pill_x;
	view.drawn_pill_width = pill_width;
}

/** Redraw and copy what changed */
static void gui_frame ( void ) {
	unsigned long start = clock_us();
	unsigned long took;
	unsigned int i;

	if ( screen.mode != GUI_MENU )
		return;
	damage_movement ( start );
	if ( view.fade.active && ( fade_alpha ( start ) == 256 ) )
		view.fade.active = 0;
#ifdef MENU_GUI_TIMING
	speed.written = 0;
	if ( view.damage_count && ! rect_overlaps ( &view.damage[0],
						     &layout.footer ) )
		damage ( &layout.footer );
#endif
	for ( i = 0 ; i < view.damage_count ; i++ ) {
		draw_menu_area ( &view.damage[i] );
		present ( &view.damage[i], 0 );
	}
	if ( view.damage_count ) {
		took = ( clock_us() - start );
#ifdef MENU_GUI_TIMING
		if ( speed.written > speed.most_written )
			speed.most_written = speed.written;
#endif
		if ( took > speed.slowest_frame_us )
			speed.slowest_frame_us = took;
		/* Some frame buffers are far slower than measured at first */
		if ( took > SLOW_FRAME_US )
			speed.motion = 0;
	}
	view.damage_count = 0;
}

/** Draw the whole page, the first time it is shown */
static void draw_first ( void ) {
	struct gui_rect all = whole_screen();
	int stale = ( ! screen_is_ours() );
	unsigned long start;
	unsigned long drawn;

	start = clock_us();
	damage_movement ( start );
	view.damage_count = 0;
	draw_menu_area ( &all );
	drawn = clock_us();
	if ( stale ) {
		/* Nothing on screen is known: write every pixel, and time it */
		present ( &all, 1 );
		speed.render_us = ( drawn - start );
		speed.copy_us = ( clock_us() - drawn );
		speed.kilopixel_us = ( ( ( speed.render_us + speed.copy_us ) *
					 1000 ) /
				       ( screen.width * screen.height ) );
		if ( ! speed.kilopixel_us )
			speed.kilopixel_us = 1;
		speed.motion = 1;
		speed.slowest_frame_us = 0;
	} else {
		present ( &all, 0 );
		if ( screen.fbcon->overlay_text )
			present ( &screen.text_area, 1 );
	}
	screen.fbcon->overlay = &gui_overlay;
	screen.fbcon->overlay_text = 0;
	screen.mode = GUI_MENU;
#ifdef MENU_GUI_TIMING
	if ( stale ) {
		damage ( &layout.footer );
		gui_frame();
	}
#endif
}

/** Area that changes between sections: everything below the row of them */
static struct gui_rect section_area ( void ) {
	struct gui_rect area = list_area();

	rect_join ( &area, &layout.panel );
	return area;
}

/** Set up movement for a newly opened page */
static void page_enter ( unsigned int current ) {
	const struct gui_row *row = find_row ( current );
	struct gui_rect area;
	int top = ( row ? row->top : 0 );
	int from_screen = ( screen_is_ours() && ( screen.mode == GUI_MENU ) );
	const struct gui_tab *tab;

	int glide;

	view.current = current;
	motion_set ( &view.highlight, top, top, 0, 0 );
	motion_set ( &view.scroll, 0, ( row ? scroll_to_show ( row, 0 ) : 0 ),
		     0, 0 );
	motion_set ( &view.pill_x_motion, 0, 0, 0, 0 );
	motion_set ( &view.pill_width_motion, 0, 0, 0, 0 );
	if ( page.current_tab >= 0 ) {
		tab = &page.tabs[page.current_tab];
		/* Glide from where the pill was on the page before */
		glide = ( from_screen && view.had_tabs &&
			  may_animate ( &layout.tabs ) );
		motion_set ( &view.pill_x_motion, view.pill_x, tab->x,
			     GLIDE_US, glide );
		motion_set ( &view.pill_width_motion, view.pill_width,
			     tab->width, GLIDE_US, glide );
		view.pill_x = tab->x;
		view.pill_width = tab->width;
	}
	if ( from_screen ) {
		area = section_area();
		if ( ! ( view.had_tabs && page.tab_count ) )
			area = whole_screen();
		fade_start ( &area, SECTION_FADE_US );
	}
	view.had_tabs = ( page.tab_count != 0 );
}

/** Move the highlight to another item */
static void select_item ( unsigned int current ) {
	const struct gui_row *row = find_row ( current );
	struct gui_rect area;
	int scroll;
	int smoothly;

	if ( ! row )
		return;
	/* The rows that lose and gain the selection change colour at once */
	area = highlight_area ( view.drawn_highlight, view.drawn_scroll );
	damage ( &area );
	area = highlight_area ( row->top, view.drawn_scroll );
	area.height = row->height;
	damage ( &area );

	view.current = current;
	scroll = scroll_to_show ( row, view.scroll.to );
	if ( scroll != view.scroll.to ) {
		area = list_area();
	} else {
		area.height = ( 2 * row->height );
	}
	smoothly = may_animate ( &area );
	motion_go ( &view.scroll, scroll, GLIDE_US, smoothly );
	motion_go ( &view.highlight, row->top, GLIDE_US, smoothly );
	fade_start ( &layout.panel, FADE_US );
	picture_select();
}

/** Start, follow or stop the countdown */
static void countdown_set ( unsigned long timeout ) {
	unsigned long left_us = ( ( timeout * 1000 ) / TICKS_PER_SEC ) * 1000;

	if ( ! timeout ) {
		if ( view.deadline_us )
			damage ( &layout.footer );
		view.deadline_us = 0;
		return;
	}
	if ( ! view.deadline_us )
		view.countdown_us = left_us;
	view.deadline_us = ( clock_us() + left_us );
}

/******************************************************************************
 *
 * The menu's interface to menu_ui.c
 *
 ******************************************************************************
 */

/**
 * Prepare to draw a menu graphically
 *
 * @v dynui		Menu
 * @ret rc		Return status code; on failure, use the text menu
 *
 * The pixel buffers are kept once allocated, because the page stays on
 * screen until the next page or the next printed text replaces it.
 */
int menu_gui_open ( struct dynamic_ui *dynui ) {
	struct fbcon *fbcon = fbcon_active;
	const struct gui_pack *pack;
	int rc;

	if ( ! fbcon )
		return -ENODEV;
	if ( ( fbcon->pixel->len != sizeof ( uint32_t ) ) ||
	     ( ! fbcon_is_8bit ( fbcon->map ) ) )
		return -ENOTSUP;
	pack = choose_pack ( fbcon->pixel->width, fbcon->pixel->height );
	if ( ! pack )
		return -ENOTSUP;
	if ( ( rc = assets_load ( pack ) ) != 0 )
		return rc;
	if ( ( rc = screen_prepare ( fbcon ) ) != 0 )
		return rc;
	layout_compute();
	if ( ( rc = page_build ( dynui ) ) != 0 )
		return rc;
	view.first = 1;
	view.fade.active = 0;
	view.damage_count = 0;
	return 0;
}

/**
 * Draw the menu, or what changed
 *
 * @v dynui		Menu
 * @v current		Index of the selected item
 * @v timeout		Ticks until the selected item starts (0=never)
 */
void menu_gui_draw ( struct dynamic_ui *dynui __unused, unsigned int current,
		     unsigned long timeout ) {
	countdown_set ( timeout );
	if ( view.first ) {
		view.first = 0;
		page_enter ( current );
		/* Before drawing, or the panel shows the picture of the last menu */
		picture_select();
		draw_first();
		return;
	}
	if ( current != view.current )
		select_item ( current );
	gui_frame();
}

/**
 * Wait for a key, moving what moves in the meantime
 *
 * @v timeout		Ticks to wait (0=indefinite)
 * @ret key		Key pressed, or negative on timeout
 */
int menu_gui_getkey ( unsigned long timeout ) {
	unsigned long start = currticks();
	unsigned long elapsed;

	while ( is_busy() ) {
		if ( iskey() )
			return getkey ( 0 );
		elapsed = ( currticks() - start );
		if ( timeout && ( elapsed >= timeout ) )
			return -1;
		step();
		picture_poll();
		gui_frame();
	}
	if ( timeout ) {
		elapsed = ( currticks() - start );
		if ( elapsed >= timeout )
			return -1;
		timeout -= elapsed;
	}
	return getkey ( timeout );
}

/**
 * Finish with the menu
 *
 * @v chosen		Chosen item, or NULL
 *
 * Remembers the choice for the page that text continues on.
 */
void menu_gui_close ( struct dynamic_item *chosen ) {
	const char *status = ( page.status ? page.status->text : "" );

	if ( download.url )
		picture_download_end();
	memset ( &text, 0, sizeof ( text ) );
	text.icon = -1;
	snprintf ( text.status, sizeof ( text.status ), "%s", status );
	if ( chosen && chosen->name && ! menu_gui_is_tab ( chosen ) ) {
		copy_text ( text.label, sizeof ( text.label ), chosen->text,
			    field_len ( chosen->text ) );
		text.icon = find_icon ( chosen->name );
	}
	view.deadline_us = 0;
}

/******************************************************************************
 *
 * The page that text continues on
 *
 ******************************************************************************
 */

/** The box that holds the console's text */
static struct gui_rect log_box ( void ) {
	struct gui_rect box;

	box.x = layout.left;
	box.y = ( px ( TAB_TOP ) + icon_size ( ICON_HERO ) +
		  px ( PROGRESS_GAP ) + px ( PROGRESS_BAR_GAP ) +
		  px ( LOG_GAP ) );
	box.width = layout.width;
	box.height = ( layout.footer_baseline - px ( LOG_BOTTOM_GAP ) - box.y );
	return box;
}

static int progress_baseline ( void ) {
	return ( px ( TAB_TOP ) + icon_size ( ICON_HERO ) +
		 px ( PROGRESS_GAP ) );
}

/** Area of the progress line and bar */
static struct gui_rect progress_area ( void ) {
	struct gui_rect area;

	area.x = layout.left;
	area.y = ( progress_baseline() - px ( 26 ) );
	area.width = layout.width;
	area.height = ( px ( 26 ) + px ( PROGRESS_BAR_GAP ) +
			px ( PROGRESS_BAR_HEIGHT ) + px ( 4 ) );
	return area;
}

static void format_megabytes ( char *buf, size_t len, unsigned long bytes ) {
	unsigned long tenths = ( bytes / 100000 );

	snprintf ( buf, len, "%ld.%ld MB", ( tenths / 10 ), ( tenths % 10 ) );
}

static void draw_progress ( void ) {
	static const char failure_hint[] = "The message below says what went "
		"wrong. Search for it, or include it when you ask for help.";
	char numbers[48];
	char done[16];
	char total[16];
	char label[64];
	int baseline = progress_baseline();
	int y = ( baseline + px ( PROGRESS_BAR_GAP ) );
	int height = px ( PROGRESS_BAR_HEIGHT );
	int width = layout.width;
	int fill;
	int x;

	if ( text.failed ) {
		draw_text_fitted ( FONT_BODY, layout.left, baseline, width,
				   COLOUR_MUTED, failure_hint,
				   strlen ( failure_hint ) );
		return;
	}
	if ( ! text.file[0] )
		return;
	format_megabytes ( done, sizeof ( done ), text.completed );
	if ( text.total ) {
		format_megabytes ( total, sizeof ( total ), text.total );
		snprintf ( numbers, sizeof ( numbers ), "%s of %s", done,
			   total );
	} else {
		snprintf ( numbers, sizeof ( numbers ), "%s", done );
	}
	x = draw_text_before ( FONT_BODY, ( layout.left + width ), baseline,
			       COLOUR_MUTED, numbers );
	snprintf ( label, sizeof ( label ), "Downloading %s", text.file );
	draw_text_fitted ( FONT_BODY, layout.left, baseline,
			   ( x - layout.left - px ( FOOTER_GAP ) ), COLOUR_TEXT,
			   label, strlen ( label ) );
	draw_rounded_box ( layout.left, y, width, height, ( height / 2 ),
			   COLOUR_SELECTED );
	if ( text.total ) {
		fill = ( ( ( text.completed / 1024 ) * width ) /
			 ( ( text.total / 1024 ) ? ( text.total / 1024 ) : 1 ) );
		if ( fill > width )
			fill = width;
		x = layout.left;
	} else {
		/* Size unknown: a short bar travels back and forth */
		fill = ( width / 5 );
		x = ( ( clock_us() / 2000 ) % ( 2 * ( width - fill ) ) );
		if ( x > ( width - fill ) )
			x = ( 2 * ( width - fill ) - x );
		x += layout.left;
	}
	if ( fill >= height )
		draw_rounded_box ( x, y, fill, height, ( height / 2 ),
				   COLOUR_ACCENT );
	text.drawn_bar = fill;
}

static void draw_page_header ( void ) {
	int top = px ( TAB_TOP );
	int size = icon_size ( ICON_HERO );
	int x = ( layout.left + size + px ( PAGE_ICON_GAP ) );
	int width = ( layout.left + layout.width - x );
	int middle = ( top + ( size / 2 ) );
	const char *label = ( text.label[0] ? text.label : "Boot-Anything" );

	if ( text.failed ) {
		draw_icon ( find_icon ( "alert" ), ICON_HERO, layout.left, top,
			    COLOUR_BAD );
		draw_heading ( x, ( middle - px ( 14 ) ), COLOUR_BAD,
			       "Did not work", 12 );
		draw_text_fitted ( FONT_TITLE, x, ( middle + px ( 26 ) ),
				   width, COLOUR_TEXT, label,
				   strlen ( label ) );
		return;
	}
	draw_icon ( ( ( text.icon >= 0 ) ? text.icon :
		      find_icon ( "download" ) ), ICON_HERO, layout.left, top,
		    icon_colour ( text.icon, 1 ) );
	draw_text_fitted ( FONT_TITLE, x,
			   ( middle + ( cap_height ( FONT_TITLE ) / 2 ) ),
			   width, COLOUR_TEXT, label, strlen ( label ) );
}

static void draw_page_footer ( void ) {
	int baseline = layout.footer_baseline;
	int x;

	if ( ! rect_overlaps ( &layout.footer, &clip ) )
		return;
	draw_status ( text.status );
	if ( text.job_active ) {
		x = draw_text_before ( FONT_SMALL, ( layout.left + layout.width ),
				       baseline, COLOUR_MUTED, "stops" );
		draw_text_before ( FONT_SMALL, ( x - px ( KEY_GAP ) ),
				   baseline, COLOUR_TEXT, "Ctrl+C" );
	}
}

/** Draw everything of the page that falls within an area */
static void draw_text_page_area ( const struct gui_rect *area ) {
	struct gui_rect limit = whole_screen();
	struct gui_rect box = log_box();

	clip = *area;
	if ( ! rect_clip ( &clip, &limit ) )
		return;
	fill_rect ( clip.x, clip.y, clip.width, clip.height,
		    COLOUR_BACKGROUND );
	draw_page_header();
	draw_progress();
	draw_rounded_box ( box.x, box.y, box.width, box.height,
			   px ( PANEL_RADIUS ), COLOUR_PANEL );
	draw_page_footer();
}

/** Copy the text box's colour into the console's picture, behind the text */
static void paint_text_background ( struct fbcon *fbcon,
				    const struct gui_rect *area ) {
	const struct fbcon_colour_map *map = fbcon->map;
	uint32_t *pixel;
	int x;
	int y;

	for ( y = area->y ; y < ( area->y + area->height ) ; y++ ) {
		pixel = ( fbcon->picture.start + ( y * fbcon->pixel->stride ) +
			  ( area->x * sizeof ( uint32_t ) ) );
		for ( x = area->x ; x < ( area->x + area->width ) ; x++ )
			*(pixel++) = raw_colour ( map, *canvas_pixel ( x, y ) );
	}
}

/**
 * Show the page that text continues on, when text follows the menu
 *
 * @v fbcon		Frame buffer console
 */
static void gui_text_begins ( struct fbcon *fbcon ) {
	struct gui_rect all = whole_screen();
	struct gui_rect box = log_box();
	struct gui_rect area;

	if ( ( fbcon != screen.fbcon ) || ! fbcon->picture.start ) {
		/* No picture to put behind the text: clear the screen */
		clip = all;
		fill_rect ( 0, 0, screen.width, screen.height, 0 );
		present ( &all, 0 );
		screen.mode = GUI_NONE;
		return;
	}
	text.printed = fbcon->printed;
	screen.mode = GUI_TEXT;
	draw_text_page_area ( &all );
	present ( &all, 0 );
	area.x = ( box.x + px ( LOG_PADDING_X ) );
	area.y = ( box.y + px ( LOG_PADDING_Y ) );
	area.width = ( box.width - ( 2 * px ( LOG_PADDING_X ) ) );
	area.height = ( box.height - ( 2 * px ( LOG_PADDING_Y ) ) );
	paint_text_background ( fbcon, &area );
	fbcon_set_text_area ( fbcon, area.x, area.y, area.width, area.height );
	screen.text_area = area;
}

static int text_page_is_shown ( void ) {
	return ( screen_is_ours() && ( screen.mode == GUI_TEXT ) );
}

/**
 * Redraw part of the page, leaving the console's text alone
 *
 * The canvas holds only the empty text box where the console has drawn
 * its text, so the pixels around the text area are copied piece by piece:
 * above, below, left and right of it.
 */
static void redraw_text_page ( const struct gui_rect *area ) {
	const struct gui_rect *text_area = &screen.text_area;
	int text_bottom = ( text_area->y + text_area->height );
	int text_right = ( text_area->x + text_area->width );
	struct gui_rect pieces[4] = {
		{ area->x, area->y, area->width, ( text_area->y - area->y ) },
		{ area->x, text_bottom, area->width,
		  ( area->y + area->height - text_bottom ) },
		{ area->x, text_area->y, ( text_area->x - area->x ),
		  text_area->height },
		{ text_right, text_area->y,
		  ( area->x + area->width - text_right ), text_area->height },
	};
	unsigned int i;

	draw_text_page_area ( area );
	for ( i = 0 ; i < ( sizeof ( pieces ) / sizeof ( pieces[0] ) ) ; i++ ) {
		if ( rect_clip ( &pieces[i], area ) )
			present ( &pieces[i], 0 );
	}
}

/** Take the name of the file from a download's address */
static void set_file_name ( const char *message ) {
	const char *start = message;
	const char *end;
	const char *slash;

	end = strchr ( message, '?' );
	if ( ! end )
		end = ( message + strlen ( message ) );
	for ( slash = message ; slash < end ; slash++ ) {
		if ( ( *slash == '/' ) && ( ( slash + 1 ) < end ) )
			start = ( slash + 1 );
	}
	copy_text ( text.file, sizeof ( text.file ), start, ( end - start ) );
}

/**
 * Show a download's progress as a bar
 *
 * @v message		What is being downloaded
 * @v progress		Progress so far
 * @ret shown		Progress is shown, and needs no text
 */
int menu_gui_progress ( const char *message,
			const struct job_progress *progress ) {
	struct gui_rect area = progress_area();
	unsigned long tenths = ( progress->completed / 100000 );
	int width = layout.width;
	int fill;

	if ( ! text_page_is_shown() )
		return 0;
	if ( ! text.job_active ) {
		text.job_active = 1;
		text.failed = 0;
		set_file_name ( message );
		text.completed = progress->completed;
		text.total = progress->total;
		area = whole_screen();
		redraw_text_page ( &area );
		return 1;
	}
	text.completed = progress->completed;
	text.total = progress->total;
	fill = ( text.total ?
		 ( int ) ( ( ( text.completed / 1024 ) * width ) /
			   ( ( text.total / 1024 ) ? ( text.total / 1024 ) :
			     1 ) ) : -1 );
	if ( ( fill != text.drawn_bar ) || ( tenths != text.drawn_tenths ) ||
	     ( ! text.total ) ) {
		text.drawn_tenths = tenths;
		redraw_text_page ( &area );
	}
	return 1;
}

/**
 * Show how a download ended
 *
 * @v rc		Return status code
 */
void menu_gui_progress_done ( int rc ) {
	struct gui_rect all = whole_screen();

	if ( ! text_page_is_shown() )
		return;
	text.job_active = 0;
	if ( rc == 0 ) {
		if ( text.total )
			text.completed = text.total;
	} else {
		text.failed = 1;
	}
	redraw_text_page ( &all );
	text.printed = screen.fbcon->printed;
}

/**
 * Notice a command that failed with a message
 *
 * @v rc		Return status code of the command
 *
 * Commands that fail without saying anything are tests, like isset;
 * those that print something and fail are what people need to see.
 */
void menu_gui_command_done ( int rc ) {
	struct gui_rect all = whole_screen();
	unsigned long printed;

	if ( ! text_page_is_shown() )
		return;
	printed = screen.fbcon->printed;
	if ( rc && ( printed != text.printed ) && ! text.failed ) {
		text.failed = 1;
		redraw_text_page ( &all );
	}
	text.printed = printed;
}
