/* Building short lines of text for the screen without a C library. */

#ifndef COMMON_TEXT_H
#define COMMON_TEXT_H

#include <stddef.h>
#include <stdint.h>

#define TEXT_CAPACITY 256

/* Always ends in a zero byte; text that does not fit is cut off. */
struct text {
	char chars[TEXT_CAPACITY];
	size_t length;
};

void text_clear(struct text *text);
void text_add(struct text *text, const char *more);
void text_add_char(struct text *text, char character);
void text_add_int(struct text *text, int64_t number);
/* At least `digits` digits, with leading zeros. */
void text_add_padded(struct text *text, int64_t number, unsigned int digits);
/* "$1,250" or "-$40". */
void text_add_money(struct text *text, int64_t dollars);
/* "1:05.27" from milliseconds. */
void text_add_time(struct text *text, int64_t milliseconds);
/* "1st", "2nd", "3rd", "4th"... */
void text_add_ordinal(struct text *text, int number);

#endif /* COMMON_TEXT_H */
