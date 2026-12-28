#ifndef _IPXE_MENU_GUI_H
#define _IPXE_MENU_GUI_H

/** @file
 *
 * Graphical drawing for menus
 *
 */

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

struct dynamic_ui;
struct dynamic_item;

extern int menu_gui_open ( struct dynamic_ui *dynui );
extern void menu_gui_draw ( struct dynamic_ui *dynui, unsigned int current,
			    unsigned long timeout_s );
extern int menu_gui_is_tab ( const struct dynamic_item *item );
extern struct dynamic_item * menu_gui_adjacent_tab ( struct dynamic_ui *dynui,
						     int key );

#endif /* _IPXE_MENU_GUI_H */
