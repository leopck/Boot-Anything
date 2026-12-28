/* sscanf() and fscanf(), for numbers, words and character sets. */

#include <ctype.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "scan.h"

enum scan_size { SCAN_INT, SCAN_CHAR, SCAN_SHORT, SCAN_LONG, SCAN_LONG_LONG };

static void store_integer(va_list *arguments, enum scan_size size, long long value)
{
	switch (size) {
	case SCAN_CHAR:
		*va_arg(*arguments, signed char *) = (signed char)value;
		break;
	case SCAN_SHORT:
		*va_arg(*arguments, short *) = (short)value;
		break;
	case SCAN_LONG:
		*va_arg(*arguments, long *) = (long)value;
		break;
	case SCAN_LONG_LONG:
		*va_arg(*arguments, long long *) = value;
		break;
	default:
		*va_arg(*arguments, int *) = (int)value;
	}
}

/* Whether `character` is in a set such as "[^\n]"; `set` points after the '['. */
static bool is_in_set(const char *set, const char *set_end, char character)
{
	bool is_inverted = *set == '^';
	if (is_inverted)
		set++;
	bool is_found = memchr(set, character, (size_t)(set_end - set)) != NULL;
	return is_found != is_inverted;
}

static const char *set_end(const char *set)
{
	const char *at = set + (*set == '^');
	if (*at == ']')
		at++;
	while (*at && *at != ']')
		at++;
	return at;
}

/* Reads a word or a set into `out`, or skips it when `out` is NULL. */
static const char *scan_text(const char *in, char *out, int width, const char *set, const char *end)
{
	const char *start = in;
	while (*in && (width == 0 || in - start < width) &&
	       (set ? is_in_set(set, end, *in) : !isspace((unsigned char)*in))) {
		if (out)
			*out++ = *in;
		in++;
	}
	if (out && in != start)
		*out = 0;
	return in;
}

int libc_scan(const char *text, const char *format, va_list original, size_t *used)
{
	va_list arguments;
	va_copy(arguments, original);
	const char *in = text;
	int stored = 0;
	bool is_input_over = false;
	for (const char *at = format; *at && !is_input_over; at++) {
		if (isspace((unsigned char)*at)) {
			while (isspace((unsigned char)*in))
				in++;
			continue;
		}
		if (*at != '%' || at[1] == '%') {
			at += *at == '%';
			if (*in != *at) {
				is_input_over = true;
				break;
			}
			in++;
			continue;
		}
		at++;
		bool is_skipped = *at == '*';
		at += is_skipped;
		int width = 0;
		for (; isdigit((unsigned char)*at); at++)
			width = width * 10 + (*at - '0');
		enum scan_size size = SCAN_INT;
		if (*at == 'h')
			size = at[1] == 'h' ? (at++, SCAN_CHAR) : SCAN_SHORT, at++;
		else if (*at == 'l')
			size = at[1] == 'l' ? (at++, SCAN_LONG_LONG) : SCAN_LONG, at++;
		else if (*at == 'z')
			size = SCAN_LONG, at++;
		if (*at == 'n') {
			if (!is_skipped)
				store_integer(&arguments, size, in - text);
			continue;
		}
		if (*at != 'c' && *at != '[')
			while (isspace((unsigned char)*in))
				in++;
		if (!*in) {
			is_input_over = true;
			break;
		}
		const char *start = in;
		char *end;
		switch (*at) {
		case 'd':
		case 'i':
		case 'u':
		case 'x':
		case 'X':
		case 'o': {
			int base = *at == 'x' || *at == 'X' ? 16 : *at == 'o' ? 8 : *at == 'i' ? 0 : 10;
			char number[32];
			size_t length = strlen(in);
			if (width && (size_t)width < length)
				length = (size_t)width;
			if (length >= sizeof(number))
				length = sizeof(number) - 1;
			memcpy(number, in, length);
			number[length] = 0;
			long long value = strtoll(number, &end, base);
			in += end - number;
			if (!is_skipped && in != start)
				store_integer(&arguments, size, value);
			break;
		}
		case 'f':
		case 'g':
		case 'e': {
			double value = strtod(in, &end);
			in = end;
			if (!is_skipped && in != start) {
				if (size == SCAN_LONG)
					*va_arg(arguments, double *) = value;
				else
					*va_arg(arguments, float *) = (float)value;
			}
			break;
		}
		case 's':
			in = scan_text(in, is_skipped ? NULL : va_arg(arguments, char *), width, NULL, NULL);
			break;
		case '[': {
			const char *set = at + 1;
			at = set_end(set);
			in = scan_text(in, is_skipped ? NULL : va_arg(arguments, char *), width, set, at);
			break;
		}
		case 'c': {
			int count = width ? width : 1;
			char *out = is_skipped ? NULL : va_arg(arguments, char *);
			for (; count > 0 && *in; count--, in++) {
				if (out)
					*out++ = *in;
			}
			break;
		}
		default:
			is_input_over = true;
		}
		if (in == start) {
			break;
		}
		stored += !is_skipped;
	}
	va_end(arguments);
	*used = (size_t)(in - text);
	return stored == 0 && is_input_over && !*in ? EOF : stored;
}

int vsscanf(const char *text, const char *format, va_list arguments)
{
	size_t used;
	return libc_scan(text, format, arguments, &used);
}

int sscanf(const char *text, const char *format, ...)
{
	va_list arguments;
	va_start(arguments, format);
	size_t used;
	int stored = libc_scan(text, format, arguments, &used);
	va_end(arguments);
	return stored;
}
