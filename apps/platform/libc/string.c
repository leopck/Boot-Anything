/* Text functions of the C library. memcpy, memset, memmove and memcmp are in efi_main.c, because
 * every app needs them. */

#include <ctype.h>
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

int errno;

void *memchr(const void *memory, int value, size_t length)
{
	const unsigned char *bytes = memory;
	for (size_t i = 0; i < length; i++) {
		if (bytes[i] == (unsigned char)value)
			return (void *)(bytes + i);
	}
	return NULL;
}

size_t strlen(const char *text)
{
	size_t length = 0;
	while (text[length])
		length++;
	return length;
}

size_t strnlen(const char *text, size_t limit)
{
	size_t length = 0;
	while (length < limit && text[length])
		length++;
	return length;
}

int strcmp(const char *first, const char *second)
{
	return strncmp(first, second, SIZE_MAX);
}

int strncmp(const char *first, const char *second, size_t limit)
{
	for (size_t i = 0; i < limit; i++) {
		int difference = (unsigned char)first[i] - (unsigned char)second[i];
		if (difference || !first[i])
			return difference;
	}
	return 0;
}

int strcasecmp(const char *first, const char *second)
{
	return strncasecmp(first, second, SIZE_MAX);
}

int strncasecmp(const char *first, const char *second, size_t limit)
{
	for (size_t i = 0; i < limit; i++) {
		int difference = tolower((unsigned char)first[i]) - tolower((unsigned char)second[i]);
		if (difference || !first[i])
			return difference;
	}
	return 0;
}

char *strcpy(char *destination, const char *source)
{
	return memcpy(destination, source, strlen(source) + 1);
}

/* As the standard says: pads with zeros, and leaves the end unterminated if the source is long. */
char *strncpy(char *destination, const char *source, size_t limit)
{
	size_t length = strnlen(source, limit);
	memcpy(destination, source, length);
	memset(destination + length, 0, limit - length);
	return destination;
}

char *strcat(char *destination, const char *source)
{
	strcpy(destination + strlen(destination), source);
	return destination;
}

char *strncat(char *destination, const char *source, size_t limit)
{
	char *end = destination + strlen(destination);
	size_t length = strnlen(source, limit);
	memcpy(end, source, length);
	end[length] = 0;
	return destination;
}

char *strchr(const char *text, int character)
{
	for (;; text++) {
		if (*text == (char)character)
			return (char *)text;
		if (!*text)
			return NULL;
	}
}

char *strrchr(const char *text, int character)
{
	const char *found = NULL;
	for (;; text++) {
		if (*text == (char)character)
			found = text;
		if (!*text)
			return (char *)found;
	}
}

char *strstr(const char *text, const char *part)
{
	size_t length = strlen(part);
	for (; *text; text++) {
		if (strncmp(text, part, length) == 0)
			return (char *)text;
	}
	return length ? NULL : (char *)text;
}

char *strdup(const char *text)
{
	size_t size = strlen(text) + 1;
	return memcpy(malloc(size), text, size);
}

char *strerror(int error)
{
	switch (error) {
	case 0:
		return "No error";
	case ENOENT:
		return "No such file";
	case ENOMEM:
		return "Not enough memory";
	case EROFS:
		return "Files cannot be written here";
	default:
		return "Error";
	}
}
