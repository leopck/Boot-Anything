/* Memory, numbers and ending, from the C library. */

#include <ctype.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "efi_platform.h"

/* Memory comes from the platform, which stops the app with a message when none is left. */

void *malloc(size_t size)
{
	return platform_allocate(size);
}

void *calloc(size_t count, size_t size)
{
	if (size && count > SIZE_MAX / size)
		platform_fail("This app asked for more memory than a computer can have.");
	return platform_allocate(count * size);
}

void *realloc(void *memory, size_t size)
{
	void *grown = platform_allocate(size);
	if (memory) {
		size_t old_size = efi_allocated_size(memory);
		memcpy(grown, memory, old_size < size ? old_size : size);
		platform_free(memory);
	}
	return grown;
}

void free(void *memory)
{
	platform_free(memory);
}

void exit(int status)
{
	efi_leave(status == 0 ? EFI_SUCCESS : EFI_ABORTED);
}

void abort(void)
{
	platform_fail("The app stopped because of an error in its program.");
}

void __boot_anything_assert_failed(const char *condition, const char *file, int line)
{
	char message[256];
	snprintf(message, sizeof(message), "The app stopped because of an error in its program:\n%s, line %d: %s",
		 file, line, condition);
	platform_fail(message);
}

char *getenv(const char *name)
{
	return NULL;
}

/* Numbers */

static int digit_value(int character)
{
	if (isdigit(character))
		return character - '0';
	if (isalpha(character))
		return tolower(character) - 'a' + 10;
	return INT_MAX;
}

/* Reads an unsigned number as strtoull() does, and its sign. */
static unsigned long long parse_integer(const char *text, char **end, int base, bool *is_negative)
{
	const char *at = text;
	while (isspace((unsigned char)*at))
		at++;
	*is_negative = *at == '-';
	if (*at == '-' || *at == '+')
		at++;
	if ((base == 0 || base == 16) && at[0] == '0' && tolower((unsigned char)at[1]) == 'x' &&
	    isxdigit((unsigned char)at[2])) {
		at += 2;
		base = 16;
	} else if (base == 0) {
		base = at[0] == '0' ? 8 : 10;
	}
	unsigned long long value = 0;
	const char *digits = at;
	for (; digit_value((unsigned char)*at) < base; at++)
		value = value * base + digit_value((unsigned char)*at);
	if (end)
		*end = (char *)(at == digits ? text : at);
	return value;
}

long long strtoll(const char *text, char **end, int base)
{
	bool is_negative;
	unsigned long long value = parse_integer(text, end, base, &is_negative);
	return is_negative ? -(long long)value : (long long)value;
}

unsigned long long strtoull(const char *text, char **end, int base)
{
	bool is_negative;
	unsigned long long value = parse_integer(text, end, base, &is_negative);
	return is_negative ? -value : value;
}

long strtol(const char *text, char **end, int base)
{
	return (long)strtoll(text, end, base);
}

unsigned long strtoul(const char *text, char **end, int base)
{
	return (unsigned long)strtoull(text, end, base);
}

int atoi(const char *text)
{
	return (int)strtol(text, NULL, 10);
}

long atol(const char *text)
{
	return strtol(text, NULL, 10);
}

double strtod(const char *text, char **end)
{
	const char *at = text;
	while (isspace((unsigned char)*at))
		at++;
	double sign = *at == '-' ? -1 : 1;
	if (*at == '-' || *at == '+')
		at++;
	double value = 0;
	const char *digits = at;
	for (; isdigit((unsigned char)*at); at++)
		value = value * 10 + (*at - '0');
	if (*at == '.') {
		double scale = 0.1;
		for (at++; isdigit((unsigned char)*at); at++, scale /= 10)
			value += (*at - '0') * scale;
	}
	if (at == digits) {
		if (end)
			*end = (char *)text;
		return 0;
	}
	if (tolower((unsigned char)*at) == 'e') {
		char *exponent_end;
		long exponent = strtol(at + 1, &exponent_end, 10);
		if (exponent_end != at + 1) {
			at = exponent_end;
			for (; exponent > 0; exponent--)
				value *= 10;
			for (; exponent < 0; exponent++)
				value /= 10;
		}
	}
	if (end)
		*end = (char *)at;
	return sign * value;
}

double atof(const char *text)
{
	return strtod(text, NULL);
}

int abs(int value)
{
	return value < 0 ? -value : value;
}

long labs(long value)
{
	return value < 0 ? -value : value;
}

static unsigned long long random_state = 1;

int rand(void)
{
	random_state = random_state * 6364136223846793005ULL + 1442695040888963407ULL;
	return (int)(random_state >> 33);
}

void srand(unsigned int seed)
{
	random_state = seed;
}

/* Shell sort: short, needs no extra memory, and fast enough for the lists apps sort. */
void qsort(void *items, size_t count, size_t size, int (*compare)(const void *, const void *))
{
	char *base = items;
	char swap[size];
	for (size_t gap = count / 2; gap > 0; gap /= 2) {
		for (size_t i = gap; i < count; i++) {
			memcpy(swap, base + i * size, size);
			size_t j = i;
			for (; j >= gap && compare(base + (j - gap) * size, swap) > 0; j -= gap)
				memcpy(base + j * size, base + (j - gap) * size, size);
			memcpy(base + j * size, swap, size);
		}
	}
}
