/* LAN Lounge's screens and the state they share. main.c handles keys and time; panels.c
 * draws the bars, the side panel and the pop-up windows. */

#ifndef TYCOON_GAME_H
#define TYCOON_GAME_H

#include "cafe.h"
#include "input.h"
#include "view.h"

#define INTRO_PAGES 4
#define MESSAGE_MS 3500

enum screen { SCREEN_TITLE, SCREEN_INTRO, SCREEN_PLAY, SCREEN_END, SCREEN_QUIT };

/* Pop-up windows over the floor; time stands still while one is open. */
enum popup {
	POPUP_NONE,
	POPUP_BUILD,
	POPUP_ITEM,
	POPUP_PRICES,
	POPUP_STAFF,
	POPUP_EXPAND,
	POPUP_REPORT,
	POPUP_MENU,
};

enum speed { SPEED_PAUSED, SPEED_NORMAL, SPEED_FAST, SPEED_FASTEST, SPEEDS };

/* What can be done to the item under the cursor, in the order the pop-up lists them. */
enum item_action { ACTION_REPAIR, ACTION_UPGRADE, ACTION_SELL, ACTION_CLOSE, ITEM_ACTIONS };

enum menu_choice { MENU_RESUME, MENU_HELP, MENU_QUIT, MENU_CHOICES };
enum title_choice { TITLE_NEW, TITLE_HELP, TITLE_LEAVE, TITLE_CHOICES };

struct game {
	struct canvas canvas;
	struct art art;
	struct input input;
	struct cafe cafe;
	struct cafe demo; /* runs behind the title */
	enum screen screen;
	enum screen intro_returns_to;
	enum popup popup;
	enum speed speed;
	enum speed unpaused_speed; /* what Space returns to */
	int cursor_x;
	int cursor_y;
	int choice;        /* the highlighted line of the open pop-up or menu */
	int page;          /* of the introduction */
	enum item_action actions[ITEM_ACTIONS];
	int action_count;
	uint64_t now;
	uint64_t minutes_owed; /* in 1/1000 game minutes */
	uint32_t frame;
	char message[NOTE_LENGTH];
	uint64_t message_until;
};

void draw_top_bar(const struct game *game);
void draw_side_panel(const struct game *game);
void draw_bottom_bar(const struct game *game);
void draw_popup(const struct game *game);
void draw_intro(const struct game *game);
void draw_title_screen(const struct game *game);
void draw_end_screen(const struct game *game);

#endif /* TYCOON_GAME_H */
