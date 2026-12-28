/*
 * Graphical drawing for iPXE menus on the EFI frame buffer.
 *
 * menu_ui.c keeps handling most keys and timeouts; this file mostly draws. What an item looks
 * like depends on its name and on the TAB-separated fields of its text:
 *
 *   tab_*          a section, shown in a row at the top; Left and Right switch between them.
 *                  The one whose label equals the menu title is the current section.
 *   ICON_*         a choice: Label, Description, then pairs of fact name and fact value.
 *                  The selected choice's description and facts fill the side panel.
 *   no name        Name, Value; or vertical space when empty.
 *   no name, last  the status line: any number of fields.
 *
 * A menu without sections shows its title instead.
 */

#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <stdio.h>
#include <ipxe/keys.h>
#include <ipxe/umalloc.h>
#include <ipxe/fbcon.h>
#include <ipxe/dynui.h>
#include <ipxe/menu_gui.h>

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

/** A glyph within a menu font */
struct gui_glyph {
	/** Offset of its coverage bytes */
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
	/** Coverage bytes of all glyphs */
	const uint8_t *coverage;
	/** Horizontal positions per pixel at which glyphs are stored */
	unsigned int phases;
};

/** An icon, found by the first word of the menu item's name */
struct gui_icon {
	/** Icon name */
	const char *name;
	/** Coverage at ICON_ROW size */
	const uint8_t *row;
	/** Coverage at ICON_PANEL size */
	const uint8_t *panel;
	/** Logo colour, or zero to follow the selection */
	uint32_t colour;
};

#include "menu_gui_assets.h"

/* Canvas size, centred on whatever mode the firmware offers */
#define CANVAS_WIDTH 1024
#define CANVAS_HEIGHT 768

/* Colours */
#define COLOUR_TEXT 0xece9e2
#define COLOUR_MUTED 0x8e9a9e
#define COLOUR_ACCENT 0xf2a65a
#define COLOUR_SELECTED 0x222b2f
#define COLOUR_PANEL 0x151b1e
#define COLOUR_LINE 0x2a3438

/* Layout */
#define TITLE_X 80
#define TITLE_BASELINE 98
#define TAB_X 64
#define TAB_TOP 60
#define TAB_HEIGHT 46
#define TAB_PADDING 20
#define LIST_X 64
#define LIST_TOP 148
#define LIST_WIDTH 420
#define ROW_HEIGHT 54
#define ROW_PADDING 16
#define ROW_RADIUS 12
#define VALUE_HEIGHT 36
#define VALUE_X 220
#define SPACE_HEIGHT 18
#define PANEL_X 520
#define PANEL_WIDTH 440
#define PANEL_HEIGHT 486
#define PANEL_PADDING 36
#define PANEL_RADIUS 18
#define PANEL_LINE_HEIGHT 28
#define FACT_HEIGHT 32
#define FACT_X 130
#define FOOTER_BASELINE 706
#define FOOTER_TOP ( FOOTER_BASELINE - 48 )
#define FOOTER_RIGHT 960
#define FOOTER_GAP 24

/** Name prefix of items that are sections */
#define TAB_PREFIX "tab_"

/** The page as it should look, as 24-bit RGB */
static uint32_t *canvas;

/** The page as last copied to the screen */
static uint32_t *shown;

static uint32_t blend ( uint32_t under, uint32_t over, unsigned int coverage ) {
	uint32_t result = 0;
	unsigned int shift;
	unsigned int mixed;

	for ( shift = 0 ; shift < 24 ; shift += 8 ) {
		mixed = ( ( ( ( under >> shift ) & 0xff ) * ( 255 - coverage ) ) +
			  ( ( ( over >> shift ) & 0xff ) * coverage ) + 127 );
		result |= ( ( mixed / 255 ) << shift );
	}
	return result;
}

static void draw_pixel ( int x, int y, uint32_t colour, unsigned int coverage ) {
	uint32_t *pixel;

	if ( ( x < 0 ) || ( x >= CANVAS_WIDTH ) ||
	     ( y < 0 ) || ( y >= CANVAS_HEIGHT ) || ( coverage == 0 ) )
		return;
	pixel = &canvas[ ( y * CANVAS_WIDTH ) + x ];
	*pixel = blend ( *pixel, colour, coverage );
}

static void draw_coverage ( int x, int y, unsigned int width,
			    unsigned int height, const uint8_t *coverage,
			    uint32_t colour ) {
	unsigned int row;
	unsigned int column;

	for ( row = 0 ; row < height ; row++ ) {
		for ( column = 0 ; column < width ; column++ )
			draw_pixel ( ( x + column ), ( y + row ), colour,
				     *(coverage++) );
	}
}

/**
 * Coverage of one pixel by a rounded corner, from 16 sample points
 *
 * @v dx		Whole pixels from the corner's centre
 * @v dy		Whole pixels from the corner's centre
 * @v radius		Corner radius in pixels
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

static void draw_rounded_box ( int left, int top, int width, int height,
			       int radius, uint32_t colour ) {
	int x;
	int y;
	int dx;
	int dy;

	for ( y = 0 ; y < height ; y++ ) {
		/* Distance beyond the straight edges, measured outwards */
		dy = ( ( y < radius ) ? ( radius - 1 - y ) :
		       ( y - ( height - radius ) ) );
		for ( x = 0 ; x < width ; x++ ) {
			dx = ( ( x < radius ) ? ( radius - 1 - x ) :
			       ( x - ( width - radius ) ) );
			draw_pixel ( ( left + x ), ( top + y ), colour,
				     ( ( ( dx >= 0 ) && ( dy >= 0 ) ) ?
				       corner_coverage ( dx, dy, radius ) :
				       255 ) );
		}
	}
}

static const struct gui_glyph * find_glyph ( const struct gui_font *font,
					     char character,
					     unsigned int phase ) {
	if ( ( character < ' ' ) || ( character > '~' ) )
		character = '?';
	return &font->glyphs[ ( ( character - ' ' ) * font->phases ) + phase ];
}

static int text_width ( const struct gui_font *font, const char *text,
			size_t len ) {
	unsigned int width = 0;

	while ( len-- )
		width += find_glyph ( font, *(text++), 0 )->advance;
	return ( ( width + 32 ) / 64 );
}

static void draw_text ( const struct gui_font *font, int x, int baseline,
			uint32_t colour, const char *text, size_t len ) {
	const struct gui_glyph *glyph;
	unsigned int step = ( 64 / font->phases );
	unsigned int pen = ( x * 64 );
	unsigned int position;

	while ( len-- ) {
		/* Nearest position at which glyphs are stored */
		position = ( ( pen + ( step / 2 ) ) / step );
		glyph = find_glyph ( font, *(text++),
				     ( position % font->phases ) );
		draw_coverage ( ( ( int ) ( position / font->phases ) +
				  glyph->left ),
				( baseline + glyph->top ), glyph->width,
				glyph->height, ( font->coverage + glyph->offset ),
				colour );
		pen += glyph->advance;
	}
}

/** Draw text wrapped at spaces to fit the given width */
static void draw_paragraph ( const struct gui_font *font, int x, int baseline,
			     int width, uint32_t colour, const char *text,
			     size_t len ) {
	const char *end = ( text + len );
	const char *line = text;
	const char *line_end;
	const char *word_end;

	while ( line < end ) {
		line_end = line;
		do {
			word_end = ( line_end + ( *line_end == ' ' ) );
			while ( ( word_end < end ) && ( *word_end != ' ' ) )
				word_end++;
			if ( ( line_end != line ) &&
			     ( text_width ( font, line, ( word_end - line ) )
			       > width ) )
				break;
			line_end = word_end;
		} while ( line_end < end );
		draw_text ( font, x, baseline, colour, line,
			    ( line_end - line ) );
		baseline += PANEL_LINE_HEIGHT;
		line = ( line_end + 1 );
	}
}

/** Find the icon named by the part of the item name before its underscore */
static const struct gui_icon * find_icon ( const char *item_name ) {
	const char *underscore = strchr ( item_name, '_' );
	size_t len = ( underscore ? ( ( size_t ) ( underscore - item_name ) ) :
		       strlen ( item_name ) );
	unsigned int i;

	for ( i = 0 ; i < ( sizeof ( icons ) / sizeof ( icons[0] ) ) ; i++ ) {
		if ( ( strlen ( icons[i].name ) == len ) &&
		     ( memcmp ( icons[i].name, item_name, len ) == 0 ) )
			return &icons[i];
	}
	return NULL;
}

static uint32_t icon_colour ( const struct gui_icon *icon, int selected ) {
	if ( icon->colour )
		return icon->colour;
	return ( selected ? COLOUR_ACCENT : COLOUR_MUTED );
}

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

static int item_height ( const struct dynamic_item *item ) {
	if ( menu_gui_is_tab ( item ) )
		return 0;
	if ( item->name )
		return ROW_HEIGHT;
	return ( is_blank ( item ) ? SPACE_HEIGHT : VALUE_HEIGHT );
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

static void draw_row ( const struct dynamic_item *item, int y, int selected ) {
	const struct gui_icon *icon = find_icon ( item->name );
	int x = ( LIST_X + ROW_PADDING );
	char key;

	if ( selected )
		draw_rounded_box ( LIST_X, y, LIST_WIDTH, ROW_HEIGHT,
				   ROW_RADIUS, COLOUR_SELECTED );
	if ( icon )
		draw_coverage ( x, ( y + ( ( ROW_HEIGHT - ICON_ROW ) / 2 ) ),
				ICON_ROW, ICON_ROW, icon->row,
				icon_colour ( icon, selected ) );
	draw_text ( &font_item, ( x + ICON_ROW + 16 ), ( y + 34 ), COLOUR_TEXT,
		    item->text, field_len ( item->text ) );
	if ( item->shortcut ) {
		key = item->shortcut;
		draw_text ( &font_small,
			    ( LIST_X + LIST_WIDTH - ROW_PADDING -
			      text_width ( &font_small, &key, 1 ) ),
			    ( y + 32 ), COLOUR_MUTED, &key, 1 );
	}
}

/** Draw a section, and return where the next one starts */
static int draw_tab ( const struct dynamic_item *item, int x, int current ) {
	size_t len = strlen ( item->text );
	int width = ( text_width ( &font_item, item->text, len ) +
		      ( 2 * TAB_PADDING ) );

	if ( current )
		draw_rounded_box ( x, TAB_TOP, width, TAB_HEIGHT,
				   ( TAB_HEIGHT / 2 ), COLOUR_ACCENT );
	draw_text ( &font_item, ( x + TAB_PADDING ), ( TAB_TOP + 30 ),
		    ( current ? GUI_BACKGROUND : COLOUR_MUTED ), item->text,
		    len );
	return ( x + width );
}

static void draw_unnamed ( const struct dynamic_item *item, int y ) {
	const char *value = next_field ( item->text );

	draw_text ( &font_body, TITLE_X, ( y + 24 ), COLOUR_MUTED, item->text,
		    field_len ( item->text ) );
	if ( value )
		draw_text ( &font_body, VALUE_X, ( y + 24 ), COLOUR_TEXT,
			    value, field_len ( value ) );
}

/** Draw pairs of fact name and value, ending at the bottom of the panel */
static void draw_facts ( const char *facts ) {
	const char *field;
	const char *value;
	int x = ( PANEL_X + PANEL_PADDING );
	int y = ( LIST_TOP + PANEL_HEIGHT - PANEL_PADDING );
	int i;

	for ( field = facts ; field ; field = next_field ( value ) ) {
		value = next_field ( field );
		if ( ! value )
			break;
		y -= FACT_HEIGHT;
	}
	for ( i = 0 ; i < ( PANEL_WIDTH - ( 2 * PANEL_PADDING ) ) ; i++ )
		draw_pixel ( ( x + i ), ( y - 10 ), COLOUR_LINE, 255 );
	for ( field = facts ; field ; field = next_field ( value ) ) {
		value = next_field ( field );
		if ( ! value )
			break;
		draw_text ( &font_body, x, ( y + 24 ), COLOUR_MUTED, field,
			    field_len ( field ) );
		draw_text ( &font_body, ( x + FACT_X ), ( y + 24 ),
			    COLOUR_TEXT, value, field_len ( value ) );
		y += FACT_HEIGHT;
	}
}

static void draw_panel ( const struct dynamic_item *item ) {
	const struct gui_icon *icon = find_icon ( item->name );
	const char *description = next_field ( item->text );
	const char *facts;
	int x = ( PANEL_X + PANEL_PADDING );

	if ( ! description )
		return;
	draw_rounded_box ( PANEL_X, LIST_TOP, PANEL_WIDTH, PANEL_HEIGHT,
			   PANEL_RADIUS, COLOUR_PANEL );
	if ( icon )
		draw_coverage ( x, ( LIST_TOP + PANEL_PADDING ), ICON_PANEL,
				ICON_PANEL, icon->panel,
				icon_colour ( icon, 1 ) );
	draw_text ( &font_heading, x, ( LIST_TOP + 136 ), COLOUR_TEXT,
		    item->text, field_len ( item->text ) );
	draw_paragraph ( &font_body, x, ( LIST_TOP + 174 ),
			 ( PANEL_WIDTH - ( 2 * PANEL_PADDING ) ), COLOUR_MUTED,
			 description, field_len ( description ) );
	facts = next_field ( description );
	if ( facts )
		draw_facts ( facts );
}

static void draw_status ( const struct dynamic_item *item ) {
	const char *field;
	int x = TITLE_X;

	for ( field = item->text ; field ; field = next_field ( field ) ) {
		draw_text ( &font_small, x, FOOTER_BASELINE,
			    ( ( field == item->text ) ? COLOUR_TEXT :
			      COLOUR_MUTED ), field, field_len ( field ) );
		x += ( text_width ( &font_small, field, field_len ( field ) ) +
		       FOOTER_GAP );
	}
}

/** Draw text ending at the given position, and return where it starts */
static int draw_text_before ( int right, uint32_t colour, const char *text ) {
	size_t len = strlen ( text );
	int x = ( right - text_width ( &font_small, text, len ) );

	draw_text ( &font_small, x, FOOTER_BASELINE, colour, text, len );
	return x;
}

/** Draw a key icon ending at the given position, and return where it starts */
static int draw_key_before ( int right, const char *icon_name ) {
	int x = ( right - ICON_ROW );

	draw_coverage ( x, ( FOOTER_BASELINE - 17 ), ICON_ROW, ICON_ROW,
			find_icon ( icon_name )->row, COLOUR_TEXT );
	return x;
}

static void draw_key_hints ( int has_tabs, unsigned long timeout_s ) {
	char countdown[24];
	int x = FOOTER_RIGHT;

	if ( timeout_s ) {
		snprintf ( countdown, sizeof ( countdown ),
			   "Starting in %ld s", timeout_s );
		draw_text_before ( x, COLOUR_ACCENT, countdown );
		return;
	}
	x = draw_text_before ( x, COLOUR_MUTED, "start" );
	x = draw_text_before ( ( x - 7 ), COLOUR_TEXT, "Enter" );
	x = draw_text_before ( ( x - FOOTER_GAP ), COLOUR_MUTED, "choose" );
	x = draw_key_before ( ( x - 5 ), "updown" );
	if ( has_tabs ) {
		x = draw_text_before ( ( x - FOOTER_GAP ), COLOUR_MUTED,
				       "section" );
		draw_key_before ( ( x - 5 ), "leftright" );
	} else {
		x = draw_text_before ( ( x - FOOTER_GAP ), COLOUR_MUTED,
				       "back" );
		draw_text_before ( ( x - 7 ), COLOUR_TEXT, "Esc" );
	}
}

/** Copy changed pixels to the screen */
static void show_canvas ( void ) {
	struct fbcon_geometry *screen = fbcon_active->pixel;
	/* Unless the last page is still on screen, every pixel is unknown */
	int stale = ( ! fbcon_active->overlaid );
	uint32_t *line;
	unsigned int index = 0;
	unsigned int x;
	unsigned int y;

	line = ( fbcon_active->start +
		 ( ( ( screen->height - CANVAS_HEIGHT ) / 2 ) *
		   screen->stride ) +
		 ( ( ( screen->width - CANVAS_WIDTH ) / 2 ) * screen->len ) );
	for ( y = 0 ; y < CANVAS_HEIGHT ; y++ ) {
		for ( x = 0 ; x < CANVAS_WIDTH ; x++, index++ ) {
			if ( ( ! stale ) && ( canvas[index] == shown[index] ) )
				continue;
			line[x] = fbcon_colour ( fbcon_active, canvas[index] );
			shown[index] = canvas[index];
		}
		line = ( ( ( void * ) line ) + screen->stride );
	}
	fbcon_active->overlaid = 1;
}

/**
 * Draw the whole menu
 *
 * @v dynui		Menu
 * @v current		Index of the selected item
 * @v timeout_s		Seconds until the selected item starts (0=never)
 */
void menu_gui_draw ( struct dynamic_ui *dynui, unsigned int current,
		     unsigned long timeout_s ) {
	struct dynamic_item *item;
	unsigned int last = last_named_index ( dynui );
	unsigned int i;
	int tab_x = TAB_X;
	int y = LIST_TOP;

	for ( i = 0 ; i < ( CANVAS_WIDTH * CANVAS_HEIGHT ) ; i++ )
		canvas[i] = GUI_BACKGROUND;

	list_for_each_entry ( item, &dynui->items, list ) {
		if ( item->index > last ) {
			draw_status ( item );
			continue;
		}
		if ( menu_gui_is_tab ( item ) ) {
			tab_x = draw_tab ( item, tab_x,
					   is_current_tab ( dynui, item ) );
			continue;
		}
		if ( item->name ) {
			draw_row ( item, y, ( item->index == current ) );
		} else if ( ! is_blank ( item ) ) {
			draw_unnamed ( item, y );
		}
		if ( item->index == current )
			draw_panel ( item );
		y += item_height ( item );
	}

	if ( tab_x == TAB_X )
		draw_text ( &font_title, TITLE_X, TITLE_BASELINE, COLOUR_TEXT,
			    dynui->title, strlen ( dynui->title ) );
	draw_key_hints ( ( tab_x != TAB_X ), timeout_s );
	show_canvas();
}

/**
 * Check that a menu can be drawn graphically
 *
 * @ret rc		Return status code
 */
static int menu_gui_check ( struct dynamic_ui *dynui ) {
	struct fbcon_geometry *screen;
	struct dynamic_item *item;
	unsigned int last = last_named_index ( dynui );
	int bottom = LIST_TOP;

	if ( ! fbcon_active )
		return -ENODEV;
	screen = fbcon_active->pixel;
	if ( ( screen->len != sizeof ( uint32_t ) ) ||
	     ( ! fbcon_is_8bit ( fbcon_active->map ) ) ||
	     ( screen->width < CANVAS_WIDTH ) ||
	     ( screen->height < CANVAS_HEIGHT ) )
		return -ENOTSUP;

	list_for_each_entry ( item, &dynui->items, list ) {
		if ( item->index <= last )
			bottom += item_height ( item );
	}
	return ( ( bottom > FOOTER_TOP ) ? -ERANGE : 0 );
}

/**
 * Prepare to draw a menu graphically
 *
 * @v dynui		Menu
 * @ret rc		Return status code; on failure, use the text menu
 *
 * The page stays on screen until the next page or the next printed text
 * replaces it, so the pixel buffers are kept once allocated.
 */
int menu_gui_open ( struct dynamic_ui *dynui ) {
	size_t len = ( CANVAS_WIDTH * CANVAS_HEIGHT * sizeof ( uint32_t ) );
	int rc;

	if ( ( rc = menu_gui_check ( dynui ) ) != 0 )
		return rc;
	if ( ! canvas ) {
		canvas = umalloc ( 2 * len );
		if ( ! canvas )
			return -ENOMEM;
		shown = ( ( ( void * ) canvas ) + len );
	}
	return 0;
}
