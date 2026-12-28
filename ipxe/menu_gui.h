#ifndef _IPXE_MENU_GUI_H
#define _IPXE_MENU_GUI_H

/** @file
 *
 * Graphical menus, and the page that text continues on after a choice
 *
 */

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

struct dynamic_ui;
struct dynamic_item;
struct job_progress;

extern int menu_gui_open ( struct dynamic_ui *dynui );
extern void menu_gui_draw ( struct dynamic_ui *dynui, unsigned int current,
			    unsigned long timeout );
extern int menu_gui_getkey ( unsigned long timeout );
extern void menu_gui_close ( struct dynamic_item *chosen );
extern int menu_gui_is_tab ( const struct dynamic_item *item );
extern struct dynamic_item * menu_gui_adjacent_tab ( struct dynamic_ui *dynui,
						     int key );
extern int menu_gui_progress ( const char *message,
			       const struct job_progress *progress );
extern void menu_gui_progress_done ( int rc );
extern void menu_gui_command_done ( int rc );

#endif /* _IPXE_MENU_GUI_H */
