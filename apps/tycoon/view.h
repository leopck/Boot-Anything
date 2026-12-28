/* Drawing LAN Lounge: the floor seen from above at an angle, and the panels around it. */

#ifndef TYCOON_VIEW_H
#define TYCOON_VIEW_H

#include "cafe.h"
#include "draw.h"

#define SCREEN_WIDTH 640
#define SCREEN_HEIGHT 400
#define TOP_BAR_HEIGHT 38
#define BOTTOM_BAR_HEIGHT 48
#define PANEL_WIDTH 200
#define FLOOR_AREA_WIDTH (SCREEN_WIDTH - PANEL_WIDTH)

struct art {
	struct sprite floors[VENUES][2];
	struct sprite walls[VENUES][2][2]; /* [venue][along u or v][plain or decorated] */
	struct sprite entrance;
	struct sprite desks[TIERS][2];     /* [tier][idle or busy] */
	struct sprite snack_bar;
	struct sprite air_conditioner;
	struct sprite plant;
	struct sprite sofa;
	struct sprite people[6];           /* sitting */
	struct sprite standing[6];
	struct sprite technician;
	struct sprite broken;
	struct sprite spanner;
	struct sprite cursor;
};

void art_load(struct art *art);

/* The floor, its walls, everything on it, the people, and the cursor at (cursor_x, cursor_y)
 * unless that is negative, centred on column `centre_x`; `frame` makes the cursor blink. */
void draw_floor(const struct canvas *canvas, const struct art *art, const struct cafe *cafe,
		int centre_x, int cursor_x, int cursor_y, uint32_t frame);

/* "$1,250" for cents. */
struct text;
void text_add_cents(struct text *text, int64_t cents);

#endif /* TYCOON_VIEW_H */
