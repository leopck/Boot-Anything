/* What scan.c shares with stdio.c. */
#ifndef BOOTDECK_LIBC_SCAN_H
#define BOOTDECK_LIBC_SCAN_H

#include <stdarg.h>
#include <stddef.h>

/* Returns the number of values stored, or EOF if the text ended first. Sets `*used` to how much
 * of the text it read. */
int libc_scan(const char *text, const char *format, va_list arguments, size_t *used);

#endif
