/*
 * bdmenu: draws one page of Boot-Anything's menu on the Linux frame buffer, with the look of
 * ipxe/menu_gui.c, and prints what the person chose.
 *
 *   bdmenu PAGE_FILE     draw the page, wait for the answer, print it on standard output
 *   bdmenu --text        give the screen back to the text console
 *
 * Exit status: 0 for an answer, 2 when Esc was pressed, 1 on errors.
 *
 * PAGE_FILE has one record per line, with fields separated by tabs:
 *
 *   title    TEXT                                 heading of a page without sections
 *   section  LABEL                                a section; Left and Right switch between them
 *   item     SECTION ID ICON LABEL DESCRIPTION [FACT VALUE]...
 *   row      NAME VALUE                           a line of information under the items
 *   message  ICON HEADING TEXT                    a page that explains something
 *   qr       TEXT                                 show a sign-in link beside the message
 *   watch    PATH [PATH]...                       ask for a refresh when one of these files appears
 *   progress DONE TOTAL                           a bar on a message page
 *   input    secret|plain PROMPT [INITIAL]        a text field on a message page
 *   status   FIELD [FIELD]...                     the line at the bottom left
 *   default  ID                                   the item selected first
 *   nowait                                        draw the page and leave it on screen
 *
 * Without a usable frame buffer, the same page is shown as numbered text.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#define _GNU_SOURCE
#include <cpuid.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/kd.h>
#include <poll.h>
#include <qrcodegen/qrcodegen.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

struct gui_glyph {
	uint32_t offset;
	int8_t left;
	int8_t top;
	uint8_t width;
	uint8_t height;
	uint16_t advance; /* 1/64 pixels */
};

struct font {
	const struct gui_glyph *glyphs;
	unsigned int phases;
	unsigned int size;
	unsigned int ascent;
	unsigned int descent;
};

struct icon {
	const char *name;
	uint32_t colour; /* zero follows the selection */
};

struct pack {
	unsigned int scale; /* quarters: 4 for 1024x768 */
	const uint8_t *coverage;
	const struct font *fonts;
	const uint32_t *icon_offsets;
	unsigned int row_icon;
	unsigned int hero_icon;
};

#include "bdmenu_assets.h"

#define ICON_COUNT ( sizeof ( icons ) / sizeof ( icons[0] ) )

/* Layout of a 1024x768 page, as in ipxe/menu_gui.c */
#define PAGE_WIDTH 1024
#define PAGE_HEIGHT 768
#define TITLE_X 80
#define TITLE_BASELINE 98
#define TAB_X 64
#define TAB_TOP 60
#define TAB_HEIGHT 46
#define TAB_PADDING 20
#define LIST_X 64
#define LIST_TOP 148
#define LIST_WIDTH 436
#define ROW_HEIGHT 54
#define ROW_PADDING 16
#define ROW_RADIUS 12
#define VALUE_HEIGHT 36
#define VALUE_X 220
#define PANEL_X 520
#define PANEL_WIDTH 440
#define PANEL_HEIGHT 486
#define PANEL_PADDING 36
#define PANEL_RADIUS 18
#define LINE_HEIGHT 28
#define FACT_HEIGHT 32
#define FACT_X 130
#define FOOTER_BASELINE 706
#define FOOTER_RIGHT 960
#define FOOTER_GAP 24
#define MESSAGE_X 160
#define MESSAGE_WIDTH 704
#define MESSAGE_TOP 200
#define FIELD_HEIGHT 52
#define MAX_RECORDS 128
#define MAX_FIELDS 24
#define MAX_INPUT 128
#define ROWS_PER_PAGE 9
#define QR_VERSION 10
#define QR_MARGIN 4
#define QR_WIDTH 286
#define QR_X 658
#define WATCH_POLL_MS 100

enum key { KEY_NONE, KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_ENTER, KEY_ESC, KEY_BACKSPACE, KEY_CHAR };

struct record {
	int count;
	char *field[MAX_FIELDS];
};

struct page {
	struct record records[MAX_RECORDS];
	int count;
	const char *title;
	const char *sections[16];
	int section_count;
	struct record *items[MAX_RECORDS];
	int item_count;
	struct record *rows[MAX_RECORDS];
	int row_count;
	struct record *message;
	const char *qr;
	struct record *watch;
	struct record *progress;
	struct record *input;
	struct record *status;
	const char *default_id;
	int nowait;
};

struct screen {
	uint8_t *memory;
	size_t memory_size;
	unsigned int width;
	unsigned int height;
	unsigned int stride;
	struct fb_var_screeninfo info;
	uint32_t *canvas;
	unsigned int canvas_width;
	unsigned int canvas_height;
	const struct pack *pack;
};

static struct screen screen;
static int tty = -1;
static struct termios saved_termios;

/* Reading the page */

static int split ( char *line, struct record *record ) {
	char *field = line;
	char *tab;

	record->count = 0;
	while ( record->count < MAX_FIELDS ) {
		record->field[record->count++] = field;
		tab = strchr ( field, '\t' );
		if ( ! tab )
			break;
		*tab = '\0';
		field = ( tab + 1 );
	}
	return record->count;
}

static const char * field ( const struct record *record, int index ) {
	return ( ( index < record->count ) ? record->field[index] : "" );
}

static int read_page ( const char *path, struct page *page ) {
	static char text[65536];
	FILE *file = fopen ( path, "r" );
	size_t len;
	char *line;
	char *end;
	struct record *record;
	const char *kind;

	if ( ! file ) {
		perror ( path );
		return -1;
	}
	len = fread ( text, 1, ( sizeof ( text ) - 1 ), file );
	fclose ( file );
	text[len] = '\0';
	memset ( page, 0, sizeof ( *page ) );
	for ( line = text ; *line && ( page->count < MAX_RECORDS ) ; line = end ) {
		end = strchr ( line, '\n' );
		if ( end )
			*(end++) = '\0';
		else
			end = ( line + strlen ( line ) );
		record = &page->records[page->count++];
		split ( line, record );
		kind = record->field[0];
		if ( strcmp ( kind, "title" ) == 0 ) {
			page->title = field ( record, 1 );
		} else if ( ( strcmp ( kind, "section" ) == 0 ) && ( page->section_count < 16 ) ) {
			page->sections[page->section_count++] = field ( record, 1 );
		} else if ( ( strcmp ( kind, "item" ) == 0 ) && ( record->count >= 5 ) ) {
			page->items[page->item_count++] = record;
		} else if ( strcmp ( kind, "row" ) == 0 ) {
			page->rows[page->row_count++] = record;
		} else if ( strcmp ( kind, "message" ) == 0 ) {
			page->message = record;
		} else if ( strcmp ( kind, "qr" ) == 0 ) {
			page->qr = field ( record, 1 );
		} else if ( strcmp ( kind, "watch" ) == 0 ) {
			page->watch = record;
		} else if ( strcmp ( kind, "progress" ) == 0 ) {
			page->progress = record;
		} else if ( strcmp ( kind, "input" ) == 0 ) {
			page->input = record;
		} else if ( strcmp ( kind, "status" ) == 0 ) {
			page->status = record;
		} else if ( strcmp ( kind, "default" ) == 0 ) {
			page->default_id = field ( record, 1 );
		} else if ( strcmp ( kind, "nowait" ) == 0 ) {
			page->nowait = 1;
		}
	}
	return 0;
}

/* Keys */

static void restore_tty ( void ) {
	if ( tty >= 0 )
		tcsetattr ( tty, TCSANOW, &saved_termios );
}

static int open_tty ( void ) {
	struct termios raw;

	tty = open ( "/dev/tty", O_RDWR );
	if ( tty < 0 )
		return -1;
	tcgetattr ( tty, &saved_termios );
	raw = saved_termios;
	raw.c_lflag &= ~( ICANON | ECHO );
	raw.c_iflag &= ~( ICRNL | IXON );
	raw.c_cc[VMIN] = 1;
	raw.c_cc[VTIME] = 0;
	tcsetattr ( tty, TCSANOW, &raw );
	atexit ( restore_tty );
	return 0;
}

static int has_input ( int timeout_ms ) {
	struct pollfd poll_tty = { .fd = tty, .events = POLLIN };

	return ( poll ( &poll_tty, 1, timeout_ms ) > 0 );
}

static enum key read_key ( char *character ) {
	unsigned char byte;
	unsigned char sequence[2];

	if ( read ( tty, &byte, 1 ) != 1 )
		return KEY_ESC;
	if ( byte == 0x1b ) {
		if ( ! has_input ( 60 ) )
			return KEY_ESC;
		if ( read ( tty, sequence, 2 ) != 2 )
			return KEY_NONE;
		switch ( sequence[1] ) {
		case 'A': return KEY_UP;
		case 'B': return KEY_DOWN;
		case 'C': return KEY_RIGHT;
		case 'D': return KEY_LEFT;
		default:
			/* Drain longer sequences such as Page Up */
			while ( has_input ( 10 ) && ( read ( tty, &byte, 1 ) == 1 ) && ( byte != '~' ) )
				;
			return KEY_NONE;
		}
	}
	if ( ( byte == '\r' ) || ( byte == '\n' ) )
		return KEY_ENTER;
	if ( ( byte == 0x7f ) || ( byte == 0x08 ) )
		return KEY_BACKSPACE;
	if ( byte == '\t' )
		return KEY_RIGHT;
	*character = ( char ) byte;
	return ( ( byte >= ' ' ) && ( byte <= '~' ) ) ? KEY_CHAR : KEY_NONE;
}

/* The frame buffer */

static int open_screen ( void ) {
	struct fb_fix_screeninfo fixed;
	unsigned int i;
	int fb = open ( "/dev/fb0", O_RDWR );

	if ( fb < 0 )
		return -1;
	if ( ( ioctl ( fb, FBIOGET_VSCREENINFO, &screen.info ) != 0 ) ||
	     ( ioctl ( fb, FBIOGET_FSCREENINFO, &fixed ) != 0 ) ||
	     ( screen.info.bits_per_pixel != 32 ) ) {
		close ( fb );
		return -1;
	}
	screen.width = screen.info.xres;
	screen.height = screen.info.yres;
	screen.stride = fixed.line_length;
	screen.memory_size = ( ( size_t ) fixed.line_length * screen.info.yres_virtual );
	screen.memory = mmap ( NULL, screen.memory_size, ( PROT_READ | PROT_WRITE ), MAP_SHARED, fb, 0 );
	close ( fb );
	if ( screen.memory == MAP_FAILED )
		return -1;
	/* The largest scale whose page fits on the screen */
	for ( i = 0 ; i < ( sizeof ( packs ) / sizeof ( packs[0] ) ) ; i++ ) {
		screen.pack = &packs[i];
		if ( ( ( PAGE_WIDTH * packs[i].scale / 4 ) <= screen.width ) &&
		     ( ( PAGE_HEIGHT * packs[i].scale / 4 ) <= screen.height ) )
			break;
	}
	if ( ( PAGE_WIDTH * screen.pack->scale / 4 ) > screen.width ||
	     ( PAGE_HEIGHT * screen.pack->scale / 4 ) > screen.height )
		return -1;
	screen.canvas_width = ( PAGE_WIDTH * screen.pack->scale / 4 );
	screen.canvas_height = ( PAGE_HEIGHT * screen.pack->scale / 4 );
	screen.canvas = calloc ( ( size_t ) screen.canvas_width * screen.canvas_height, sizeof ( uint32_t ) );
	return ( screen.canvas ? 0 : -1 );
}

/* Page coordinates to pixels */
static int px ( int value ) {
	return ( ( value * ( int ) screen.pack->scale ) + 2 ) / 4;
}

static uint32_t blend ( uint32_t under, uint32_t over, unsigned int coverage ) {
	uint32_t result = 0;
	unsigned int shift;

	for ( shift = 0 ; shift < 24 ; shift += 8 ) {
		result |= ( ( ( ( ( under >> shift ) & 0xff ) * ( 255 - coverage ) ) +
			      ( ( ( over >> shift ) & 0xff ) * coverage ) + 127 ) / 255 ) << shift;
	}
	return result;
}

static void draw_pixel ( int x, int y, uint32_t colour, unsigned int coverage ) {
	uint32_t *pixel;

	if ( ( x < 0 ) || ( y < 0 ) || ( x >= ( int ) screen.canvas_width ) ||
	     ( y >= ( int ) screen.canvas_height ) || ( coverage == 0 ) )
		return;
	pixel = &screen.canvas[ ( y * screen.canvas_width ) + x ];
	*pixel = ( ( coverage == 255 ) ? colour : blend ( *pixel, colour, coverage ) );
}

static void fill ( int x, int y, int width, int height, uint32_t colour ) {
	int i;
	int j;

	for ( j = 0 ; j < height ; j++ ) {
		for ( i = 0 ; i < width ; i++ )
			draw_pixel ( x + i, y + j, colour, 255 );
	}
}

static void draw_coverage ( int x, int y, int width, int height, const uint8_t *coverage, uint32_t colour ) {
	int row;
	int column;

	for ( row = 0 ; row < height ; row++ ) {
		for ( column = 0 ; column < width ; column++ )
			draw_pixel ( x + column, y + row, colour, *(coverage++) );
	}
}

static unsigned int corner_coverage ( int dx, int dy, int radius ) {
	int limit = ( 64 * radius * radius );
	unsigned int inside = 0;
	int sx;
	int sy;
	int i;

	for ( i = 0 ; i < 16 ; i++ ) {
		sx = ( ( 8 * dx ) + 1 + ( 2 * ( i % 4 ) ) );
		sy = ( ( 8 * dy ) + 1 + ( 2 * ( i / 4 ) ) );
		if ( ( ( sx * sx ) + ( sy * sy ) ) <= limit )
			inside++;
	}
	return ( ( inside * 255 ) / 16 );
}

/* A box with rounded corners, in pixels */
static void draw_box ( int left, int top, int width, int height, int radius, uint32_t colour ) {
	int x;
	int y;
	int dx;
	int dy;

	for ( y = 0 ; y < height ; y++ ) {
		dy = ( ( y < radius ) ? ( radius - 1 - y ) : ( y - ( height - radius ) ) );
		for ( x = 0 ; x < width ; x++ ) {
			dx = ( ( x < radius ) ? ( radius - 1 - x ) : ( x - ( width - radius ) ) );
			draw_pixel ( left + x, top + y, colour,
				     ( ( ( dx >= 0 ) && ( dy >= 0 ) ) ? corner_coverage ( dx, dy, radius ) : 255 ) );
		}
	}
}

static const struct gui_glyph * find_glyph ( const struct font *font, char character, unsigned int phase ) {
	if ( ( character < ' ' ) || ( character > '~' ) )
		character = '?';
	return &font->glyphs[ ( ( character - ' ' ) * font->phases ) + phase ];
}

/* Width in pixels */
static int text_width ( enum font_id id, const char *text, size_t len ) {
	const struct font *font = &screen.pack->fonts[id];
	unsigned int width = 0;

	while ( len-- )
		width += find_glyph ( font, *(text++), 0 )->advance;
	return ( int ) ( ( width + 32 ) / 64 );
}

/* Text at a position in pixels */
static void draw_text ( enum font_id id, int x, int baseline, uint32_t colour, const char *text, size_t len ) {
	const struct font *font = &screen.pack->fonts[id];
	const struct gui_glyph *glyph;
	unsigned int step = ( 64 / font->phases );
	unsigned int pen = ( ( unsigned int ) x * 64 );
	unsigned int position;

	while ( len-- ) {
		position = ( ( pen + ( step / 2 ) ) / step );
		glyph = find_glyph ( font, *(text++), ( position % font->phases ) );
		draw_coverage ( ( int ) ( position / font->phases ) + glyph->left, baseline + glyph->top,
				glyph->width, glyph->height, ( screen.pack->coverage + glyph->offset ), colour );
		pen += glyph->advance;
	}
}

static void draw_string ( enum font_id id, int x, int baseline, uint32_t colour, const char *text ) {
	draw_text ( id, px ( x ), px ( baseline ), colour, text, strlen ( text ) );
}

/* Text wrapped at spaces; returns the baseline after the last line */
static int draw_paragraph ( enum font_id id, int x, int baseline, int width, uint32_t colour, const char *text ) {
	const char *end = ( text + strlen ( text ) );
	const char *line = text;
	const char *line_end;
	const char *word_end;

	while ( line < end ) {
		line_end = line;
		do {
			word_end = ( line_end + ( *line_end == ' ' ) );
			while ( ( word_end < end ) && ( *word_end != ' ' ) )
				word_end++;
			if ( ( line_end != line ) && ( text_width ( id, line, ( size_t ) ( word_end - line ) ) > px ( width ) ) )
				break;
			line_end = word_end;
		} while ( line_end < end );
		draw_text ( id, px ( x ), px ( baseline ), colour, line, ( size_t ) ( line_end - line ) );
		baseline += LINE_HEIGHT;
		line = ( line_end + 1 );
	}
	return baseline;
}

static int find_icon ( const char *name ) {
	unsigned int i;

	for ( i = 0 ; i < ICON_COUNT ; i++ ) {
		if ( strcmp ( icons[i].name, name ) == 0 )
			return ( int ) i;
	}
	return -1;
}

static void draw_icon ( const char *name, int hero, int x, int y, uint32_t colour ) {
	int index = find_icon ( name );
	int size = ( int ) ( hero ? screen.pack->hero_icon : screen.pack->row_icon );

	if ( index < 0 )
		return;
	if ( icons[index].colour )
		colour = icons[index].colour;
	draw_coverage ( px ( x ), px ( y ), size, size,
			( screen.pack->coverage + screen.pack->icon_offsets[ ( 2 * index ) + hero ] ), colour );
}

/* Copy the page to the middle of the screen */
static void show ( void ) {
	struct fb_var_screeninfo *info = &screen.info;
	unsigned int left = ( ( screen.width - screen.canvas_width ) / 2 );
	unsigned int top = ( ( screen.height - screen.canvas_height ) / 2 );
	unsigned int x;
	unsigned int y;
	uint32_t colour;
	uint32_t *line;

	for ( y = 0 ; y < screen.height ; y++ ) {
		line = ( uint32_t * ) ( screen.memory + ( ( size_t ) ( y + info->yoffset ) * screen.stride ) );
		for ( x = 0 ; x < screen.width ; x++ ) {
			colour = COLOUR_BACKGROUND;
			if ( ( x >= left ) && ( x < ( left + screen.canvas_width ) ) &&
			     ( y >= top ) && ( y < ( top + screen.canvas_height ) ) )
				colour = screen.canvas[ ( ( y - top ) * screen.canvas_width ) + ( x - left ) ];
			line[x] = ( ( ( ( colour >> 16 ) & 0xff ) << info->red.offset ) |
				    ( ( ( colour >> 8 ) & 0xff ) << info->green.offset ) |
				    ( ( colour & 0xff ) << info->blue.offset ) );
		}
	}
}

/* Drawing a page */

struct state {
	int section;
	int selected; /* index into page->items */
	char input[MAX_INPUT];
	size_t input_len;
};

static int in_section ( const struct page *page, const struct record *item, int section ) {
	return ( ( page->section_count == 0 ) || ( strcmp ( field ( item, 1 ), page->sections[section] ) == 0 ) );
}

static int draw_tab ( const char *label, int x, int current ) {
	int width = ( text_width ( FONT_ITEM, label, strlen ( label ) ) + px ( 2 * TAB_PADDING ) );

	if ( current )
		draw_box ( x, px ( TAB_TOP ), width, px ( TAB_HEIGHT ), px ( TAB_HEIGHT / 2 ), COLOUR_ACCENT );
	draw_text ( FONT_ITEM, x + px ( TAB_PADDING ), px ( TAB_TOP + 30 ),
		    ( current ? COLOUR_BACKGROUND : COLOUR_MUTED ), label, strlen ( label ) );
	return ( x + width );
}

static void draw_row ( const struct record *item, int y, int number, int selected ) {
	char key[4];

	if ( selected )
		draw_box ( px ( LIST_X ), px ( y ), px ( LIST_WIDTH ), px ( ROW_HEIGHT ), px ( ROW_RADIUS ), COLOUR_SELECTED );
	draw_icon ( field ( item, 3 ), 0, LIST_X + ROW_PADDING, y + ( ( ROW_HEIGHT - 24 ) / 2 ),
		    ( selected ? COLOUR_ACCENT : COLOUR_MUTED ) );
	draw_string ( FONT_ITEM, LIST_X + ROW_PADDING + 24 + 16, y + 34, COLOUR_TEXT, field ( item, 4 ) );
	if ( number <= 9 ) {
		snprintf ( key, sizeof ( key ), "%d", number );
		draw_text ( FONT_SMALL, px ( LIST_X + LIST_WIDTH - ROW_PADDING ) - text_width ( FONT_SMALL, key, 1 ),
			    px ( y + 32 ), COLOUR_MUTED, key, 1 );
	}
}

static void draw_panel ( const struct record *item ) {
	int x = ( PANEL_X + PANEL_PADDING );
	int facts = ( ( item->count - 6 ) / 2 );
	int baseline;
	int y = ( LIST_TOP + PANEL_HEIGHT - PANEL_PADDING - ( facts * FACT_HEIGHT ) );
	int i;

	draw_box ( px ( PANEL_X ), px ( LIST_TOP ), px ( PANEL_WIDTH ), px ( PANEL_HEIGHT ), px ( PANEL_RADIUS ),
		   COLOUR_PANEL );
	draw_icon ( field ( item, 3 ), 1, x, LIST_TOP + PANEL_PADDING, COLOUR_ACCENT );
	baseline = draw_paragraph ( FONT_HEADING, x, LIST_TOP + 136, PANEL_WIDTH - ( 2 * PANEL_PADDING ),
				    COLOUR_TEXT, field ( item, 4 ) );
	draw_paragraph ( FONT_BODY, x, baseline + 10, PANEL_WIDTH - ( 2 * PANEL_PADDING ), COLOUR_MUTED,
			 field ( item, 5 ) );
	if ( facts <= 0 )
		return;
	fill ( px ( x ), px ( y - 10 ), px ( PANEL_WIDTH - ( 2 * PANEL_PADDING ) ), 1, COLOUR_LINE );
	for ( i = 0 ; i < facts ; i++, y += FACT_HEIGHT ) {
		draw_string ( FONT_BODY, x, y + 24, COLOUR_MUTED, field ( item, 6 + ( 2 * i ) ) );
		draw_string ( FONT_BODY, x + FACT_X, y + 24, COLOUR_TEXT, field ( item, 7 + ( 2 * i ) ) );
	}
}

static void draw_status ( const struct page *page ) {
	int x = px ( TITLE_X );
	int i;

	if ( ! page->status )
		return;
	for ( i = 1 ; i < page->status->count ; i++ ) {
		const char *text = page->status->field[i];

		draw_text ( FONT_SMALL, x, px ( FOOTER_BASELINE ), ( ( i == 1 ) ? COLOUR_TEXT : COLOUR_MUTED ),
			    text, strlen ( text ) );
		x += ( text_width ( FONT_SMALL, text, strlen ( text ) ) + px ( FOOTER_GAP ) );
	}
}

/* Key hints from the right: pairs of key and word */
static void draw_hints ( const char *const *hints ) {
	int x = px ( FOOTER_RIGHT );

	for ( ; hints[0] ; hints += 2 ) {
		x -= text_width ( FONT_SMALL, hints[1], strlen ( hints[1] ) );
		draw_text ( FONT_SMALL, x, px ( FOOTER_BASELINE ), COLOUR_MUTED, hints[1], strlen ( hints[1] ) );
		x -= ( text_width ( FONT_SMALL, hints[0], strlen ( hints[0] ) ) + px ( 7 ) );
		draw_text ( FONT_SMALL, x, px ( FOOTER_BASELINE ), COLOUR_TEXT, hints[0], strlen ( hints[0] ) );
		x -= px ( FOOTER_GAP );
	}
}

static void draw_list ( const struct page *page, const struct state *state ) {
	static const char *const tabbed[] = { "Enter", "start", "Up Down", "choose", "Left Right", "section", NULL };
	static const char *const plain[] = { "Enter", "choose", "Up Down", "move", "Esc", "back", NULL };
	int x = px ( TAB_X );
	int y = LIST_TOP;
	int number = 0;
	int i;

	for ( i = 0 ; i < page->section_count ; i++ )
		x = draw_tab ( page->sections[i], x, ( i == state->section ) );
	if ( page->section_count == 0 )
		draw_string ( FONT_TITLE, TITLE_X, TITLE_BASELINE, COLOUR_TEXT, ( page->title ? page->title : "" ) );
	for ( i = 0 ; i < page->item_count ; i++ ) {
		if ( ! in_section ( page, page->items[i], state->section ) )
			continue;
		number++;
		if ( number > ROWS_PER_PAGE )
			break;
		draw_row ( page->items[i], y, number, ( i == state->selected ) );
		if ( i == state->selected && ( page->items[i]->count > 5 ) && *field ( page->items[i], 5 ) )
			draw_panel ( page->items[i] );
		y += ROW_HEIGHT;
	}
	for ( i = 0 ; i < page->row_count ; i++, y += VALUE_HEIGHT ) {
		draw_string ( FONT_BODY, TITLE_X, y + 24, COLOUR_MUTED, field ( page->rows[i], 1 ) );
		draw_string ( FONT_BODY, VALUE_X, y + 24, COLOUR_TEXT, field ( page->rows[i], 2 ) );
	}
	draw_hints ( page->section_count ? tabbed : plain );
}

static void draw_qr ( const char *text ) {
	uint8_t work[qrcodegen_BUFFER_LEN_FOR_VERSION ( QR_VERSION )];
	uint8_t code[sizeof ( work )];
	int cells;
	int step;
	int side;
	int x;
	int y;

	if ( ! qrcodegen_encodeText ( text, work, code, qrcodegen_Ecc_MEDIUM, 1, QR_VERSION,
				      qrcodegen_Mask_AUTO, true ) )
		return;
	cells = qrcodegen_getSize ( code );
	step = px ( QR_WIDTH ) / ( cells + 2 * QR_MARGIN );
	side = step * ( cells + 2 * QR_MARGIN );
	fill ( px ( QR_X ), px ( MESSAGE_TOP ), side, side, 0xffffff );
	for ( y = 0 ; y < cells ; y++ ) {
		for ( x = 0 ; x < cells ; x++ ) {
			if ( qrcodegen_getModule ( code, x, y ) )
				fill ( px ( QR_X ) + step * ( x + QR_MARGIN ),
				       px ( MESSAGE_TOP ) + step * ( y + QR_MARGIN ), step, step, 0 );
		}
	}
}

static void draw_message ( const struct page *page, const struct state *state ) {
	static const char *const answer[] = { "Enter", "continue", "Esc", "back", NULL };
	static const char *const none[] = { NULL };
	const struct record *message = page->message;
	int y = MESSAGE_TOP;
	char text[MAX_INPUT + 1];
	size_t i;

	if ( message ) {
		int left = ( page->qr ? TITLE_X : MESSAGE_X );
		int width = ( page->qr ? QR_X - left - PANEL_PADDING : MESSAGE_WIDTH );

		draw_icon ( field ( message, 1 ), 1, left, y, COLOUR_ACCENT );
		draw_string ( FONT_TITLE, left, y + 120, COLOUR_TEXT, field ( message, 2 ) );
		y = draw_paragraph ( FONT_BODY, left, y + 164, width, COLOUR_MUTED, field ( message, 3 ) );
		if ( page->qr ) {
			draw_qr ( page->qr );
			draw_string ( FONT_SMALL, left, MESSAGE_TOP + QR_WIDTH + LINE_HEIGHT, COLOUR_TEXT, page->qr );
		}
	}
	if ( page->progress ) {
		double done = atof ( field ( page->progress, 1 ) );
		double total = atof ( field ( page->progress, 2 ) );
		int width = ( ( total > 0 ) ? ( int ) ( MESSAGE_WIDTH * ( done / total ) ) : 0 );

		draw_box ( px ( MESSAGE_X ), px ( y + 8 ), px ( MESSAGE_WIDTH ), px ( 12 ), px ( 6 ), COLOUR_RAISED );
		if ( width > 12 )
			draw_box ( px ( MESSAGE_X ), px ( y + 8 ), px ( width > MESSAGE_WIDTH ? MESSAGE_WIDTH : width ),
				   px ( 12 ), px ( 6 ), COLOUR_ACCENT );
	}
	if ( page->input ) {
		int secret = ( strcmp ( field ( page->input, 1 ), "secret" ) == 0 );

		draw_string ( FONT_BODY, MESSAGE_X, y + 16, COLOUR_MUTED, field ( page->input, 2 ) );
		draw_box ( px ( MESSAGE_X ), px ( y + 32 ), px ( MESSAGE_WIDTH ), px ( FIELD_HEIGHT ), px ( ROW_RADIUS ),
			   COLOUR_SELECTED );
		for ( i = 0 ; i < state->input_len ; i++ )
			text[i] = ( secret ? '*' : state->input[i] );
		text[i++] = '_';
		text[i] = '\0';
		draw_string ( FONT_ITEM, MESSAGE_X + ROW_PADDING, y + 32 + 34, COLOUR_TEXT, text );
	}
	draw_hints ( ( page->input || ! page->nowait ) ? answer : none );
}

static void draw ( const struct page *page, const struct state *state ) {
	unsigned int i;

	for ( i = 0 ; i < ( screen.canvas_width * screen.canvas_height ) ; i++ )
		screen.canvas[i] = COLOUR_BACKGROUND;
	if ( page->item_count )
		draw_list ( page, state );
	else
		draw_message ( page, state );
	draw_status ( page );
	show ();
}

/* Choosing */

static int first_in_section ( const struct page *page, int section ) {
	int i;

	for ( i = 0 ; i < page->item_count ; i++ ) {
		if ( in_section ( page, page->items[i], section ) )
			return i;
	}
	return -1;
}

static int step ( const struct page *page, const struct state *state, int direction ) {
	int i;

	for ( i = state->selected + direction ; ( i >= 0 ) && ( i < page->item_count ) ; i += direction ) {
		if ( in_section ( page, page->items[i], state->section ) )
			return i;
	}
	return state->selected;
}

static int nth_in_section ( const struct page *page, int section, int number ) {
	int i;

	for ( i = 0 ; i < page->item_count ; i++ ) {
		if ( in_section ( page, page->items[i], section ) && ( --number == 0 ) )
			return i;
	}
	return -1;
}

static void choose_default ( const struct page *page, struct state *state ) {
	int i;
	int s;

	state->selected = first_in_section ( page, 0 );
	if ( ! page->default_id )
		return;
	for ( i = 0 ; i < page->item_count ; i++ ) {
		if ( strcmp ( field ( page->items[i], 2 ), page->default_id ) != 0 )
			continue;
		for ( s = 0 ; s < page->section_count ; s++ ) {
			if ( in_section ( page, page->items[i], s ) )
				state->section = s;
		}
		state->selected = i;
	}
}

/* Sample at first draw. An invariant TSC runs at a fixed rate but the firmware may
 * reset it, so this is only an estimate when the firmware exposes no timestamp. */
static void record_counter ( void ) {
	unsigned int a, b, c, d;
	double mhz = 0;
	struct timespec now;
	FILE *file;

	if ( ! __get_cpuid ( 0x80000007, &a, &b, &c, &d ) || ! ( d & ( 1u << 8 ) ) )
		return;
	if ( __get_cpuid ( 0x15, &a, &b, &c, &d ) && a && b && c )
		mhz = ( ( double ) c * b / a / 1e6 );
	else if ( __get_cpuid ( 0x16, &a, &b, &c, &d ) )
		mhz = a;
	file = fopen ( "/run/counter", "w" );
	if ( ! file )
		return;
	if ( clock_gettime ( CLOCK_MONOTONIC, &now ) == 0 )
		fprintf ( file, "%llu %.6f %.6f\n", __builtin_ia32_rdtsc (), mhz,
			  now.tv_sec + now.tv_nsec / 1e9 );
	fclose ( file );
}

/* Keep the first completed page on the same clock as Linux's /proc/uptime. */
static void record_menu_time ( void ) {
	struct timespec now;
	FILE *file = fopen ( "/run/menu-time", "wx" );

	if ( ! file )
		return;
	if ( clock_gettime ( CLOCK_BOOTTIME, &now ) == 0 )
		fprintf ( file, "%ld.%02ld\n", ( long ) now.tv_sec, now.tv_nsec / 10000000 );
	fclose ( file );
	record_counter ();
}

/* A key cancels automatic start. Preserve the selection if the network comes up later. */
static int refresh ( const struct record *watch, const char *selection ) {
	int i;

	if ( ! watch )
		return 0;
	do {
		for ( i = 1 ; i < watch->count ; i++ ) {
			if ( access ( field ( watch, i ), F_OK ) == 0 ) {
				printf ( "refresh:%s\n", selection );
				return 1;
			}
		}
	} while ( ! has_input ( WATCH_POLL_MS ) );
	return 0;
}

/* Returns the exit status; prints the answer */
static int run_graphical ( const struct page *page ) {
	struct state state = { 0 };
	enum key key;
	char character = 0;
	int chosen;

	if ( page->input && ( page->input->count > 3 ) ) {
		snprintf ( state.input, sizeof ( state.input ), "%s", field ( page->input, 3 ) );
		state.input_len = strlen ( state.input );
	}
	choose_default ( page, &state );
	draw ( page, &state );
	record_menu_time ();
	if ( page->nowait && ! page->input && ! page->item_count )
		return 0;
	const char *selection = "";
	while ( 1 ) {
		if ( refresh ( page->watch, selection ) )
			return 0;
		key = read_key ( &character );
		if ( key == KEY_ESC )
			return 2;
		if ( page->input ) {
			if ( key == KEY_ENTER ) {
				printf ( "%s\n", state.input );
				return 0;
			}
			if ( ( key == KEY_BACKSPACE ) && state.input_len )
				state.input[--state.input_len] = '\0';
			if ( ( key == KEY_CHAR ) && ( state.input_len < ( MAX_INPUT - 1 ) ) ) {
				state.input[state.input_len++] = character;
				state.input[state.input_len] = '\0';
			}
		} else if ( page->item_count ) {
			if ( ( key == KEY_ENTER ) && ( state.selected >= 0 ) ) {
				printf ( "%s\n", field ( page->items[state.selected], 2 ) );
				return 0;
			}
			if ( key == KEY_UP )
				state.selected = step ( page, &state, -1 );
			if ( key == KEY_DOWN )
				state.selected = step ( page, &state, 1 );
			if ( ( ( key == KEY_LEFT ) && ( state.section > 0 ) ) ||
			     ( ( key == KEY_RIGHT ) && ( state.section + 1 < page->section_count ) ) ) {
				state.section += ( ( key == KEY_LEFT ) ? -1 : 1 );
				state.selected = first_in_section ( page, state.section );
			}
			if ( ( key == KEY_CHAR ) && ( character >= '1' ) && ( character <= '9' ) ) {
				chosen = nth_in_section ( page, state.section, character - '0' );
				if ( chosen >= 0 ) {
					printf ( "%s\n", field ( page->items[chosen], 2 ) );
					return 0;
				}
			}
		} else if ( key == KEY_ENTER ) {
			return 0;
		}
		if ( state.selected >= 0 )
			selection = field ( page->items[state.selected], 2 );
		draw ( page, &state );
	}
}

/* The same page as text, for screens that Linux cannot draw on */
static int run_text ( const struct page *page ) {
	FILE *out = fdopen ( dup ( tty ), "w" );
	char line[MAX_INPUT];
	int numbers[MAX_RECORDS];
	int count = 0;
	int i;
	int chosen;

	restore_tty ();
	if ( ! out )
		return 1;
	fprintf ( out, "\n" );
	if ( page->message )
		fprintf ( out, "%s\n%s\n", field ( page->message, 2 ), field ( page->message, 3 ) );
	if ( page->qr )
		fprintf ( out, "%s\n", page->qr );
	if ( page->progress )
		fprintf ( out, "%s of %s bytes\n", field ( page->progress, 1 ), field ( page->progress, 2 ) );
	if ( page->title )
		fprintf ( out, "%s\n", page->title );
	for ( i = 0 ; i < page->item_count ; i++ ) {
		numbers[count++] = i;
		fprintf ( out, "%3d  %s%s%s\n", count, field ( page->items[i], 4 ),
			  ( page->section_count ? " - " : "" ), ( page->section_count ? field ( page->items[i], 1 ) : "" ) );
	}
	for ( i = 0 ; i < page->row_count ; i++ )
		fprintf ( out, "     %s: %s\n", field ( page->rows[i], 1 ), field ( page->rows[i], 2 ) );
	if ( page->nowait && ! page->input && ! page->item_count ) {
		fclose ( out );
		return 0;
	}
	fprintf ( out, "%s", ( page->input ? field ( page->input, 2 ) : ( count ? "Number: " : "Press Enter. " ) ) );
	if ( page->input )
		fprintf ( out, ": " );
	fflush ( out );
	fclose ( out );
	record_menu_time ();
	if ( refresh ( page->watch, "" ) )
		return 0;
	if ( ! fgets ( line, sizeof ( line ), stdin ) )
		return 2;
	line[strcspn ( line, "\n" )] = '\0';
	if ( page->input ) {
		printf ( "%s\n", line );
		return 0;
	}
	if ( ! count )
		return 0;
	chosen = atoi ( line );
	if ( ( chosen < 1 ) || ( chosen > count ) )
		return 2;
	printf ( "%s\n", field ( page->items[numbers[chosen - 1]], 2 ) );
	return 0;
}

static void set_console_mode ( int mode ) {
	int console = open ( "/dev/tty0", O_RDWR );

	if ( console < 0 )
		console = open ( "/dev/tty", O_RDWR );
	if ( console >= 0 ) {
		ioctl ( console, KDSETMODE, mode );
		close ( console );
	}
}

int main ( int argc, char **argv ) {
	static struct page page;

	if ( ( argc == 2 ) && ( strcmp ( argv[1], "--text" ) == 0 ) ) {
		set_console_mode ( KD_TEXT );
		return 0;
	}
	if ( argc != 2 ) {
		fprintf ( stderr, "usage: bdmenu PAGE_FILE | --text\n" );
		return 1;
	}
	if ( read_page ( argv[1], &page ) != 0 )
		return 1;
	if ( open_tty () != 0 ) {
		fprintf ( stderr, "bdmenu: no terminal: %s\n", strerror ( errno ) );
		return 1;
	}
	if ( open_screen () != 0 )
		return run_text ( &page );
	/* Stop the text console from drawing over the page */
	set_console_mode ( KD_GRAPHICS );
	return run_graphical ( &page );
}
