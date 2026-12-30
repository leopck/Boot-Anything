/* Files and formatted text, from the C library. See stdio.h for what files can do here. */

#include <ctype.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "efi_platform.h"
#include "scan.h"

struct boot_anything_file {
	const uint8_t *data;
	size_t size;
	size_t position;
	bool is_console;
	bool is_at_end;
};

static FILE console = { .is_console = true };
static FILE no_input = { .is_at_end = true };
FILE *stdin = &no_input;
FILE *stdout = &console;
FILE *stderr = &console;

/* Writing */

static void console_write(const char *text, size_t length)
{
	/* Text on the firmware's console would cover the app's picture. */
	if (efi_screen_is_open())
		return;
	char chunk[128];
	while (length) {
		size_t part = length < sizeof(chunk) - 1 ? length : sizeof(chunk) - 1;
		memcpy(chunk, text, part);
		chunk[part] = 0;
		efi_print(chunk);
		text += part;
		length -= part;
	}
}

size_t fwrite(const void *buffer, size_t size, size_t count, FILE *file)
{
	if (!file->is_console) {
		errno = EROFS;
		return 0;
	}
	console_write(buffer, size * count);
	return count;
}

int fputc(int character, FILE *file)
{
	char byte = (char)character;
	return fwrite(&byte, 1, 1, file) ? (unsigned char)byte : EOF;
}

int fputs(const char *text, FILE *file)
{
	return fwrite(text, 1, strlen(text), file) ? 0 : EOF;
}

int putchar(int character)
{
	return fputc(character, stdout);
}

int puts(const char *text)
{
	return fputs(text, stdout) == EOF ? EOF : putchar('\n');
}

int fflush(FILE *file)
{
	return 0;
}

/* Formatting. Every printf function writes through a `struct output`, which keeps what fits in
 * its buffer and counts the rest, as snprintf must. */

struct output {
	char *buffer;
	size_t size;
	size_t length;
};

static void put(struct output *output, char character)
{
	if (output->length + 1 < output->size)
		output->buffer[output->length] = character;
	output->length++;
}

static void put_repeated(struct output *output, char character, int count)
{
	for (; count > 0; count--)
		put(output, character);
}

struct format {
	bool is_left;
	bool has_plus;
	bool has_space;
	bool has_zeros;
	bool is_alternate;
	int width;
	int precision; /* -1 when not given */
};

/* Writes digits with their sign or prefix, padded as the format says. */
static void put_number(struct output *output, const struct format *format, const char *prefix, const char *digits)
{
	int digit_count = (int)strlen(digits);
	int zeros = format->precision > digit_count ? format->precision - digit_count : 0;
	int length = (int)strlen(prefix) + zeros + digit_count;
	bool pads_with_zeros = format->has_zeros && !format->is_left && format->precision < 0;
	if (pads_with_zeros && format->width > length)
		zeros += format->width - length, length = format->width;
	if (!format->is_left)
		put_repeated(output, ' ', format->width - length);
	for (; *prefix; prefix++)
		put(output, *prefix);
	put_repeated(output, '0', zeros);
	for (; *digits; digits++)
		put(output, *digits);
	if (format->is_left)
		put_repeated(output, ' ', format->width - length);
}

static void put_integer(struct output *output, const struct format *format, unsigned long long value,
			bool is_negative, unsigned int base, bool is_upper)
{
	char digits[24];
	int at = sizeof(digits) - 1;
	digits[at] = 0;
	const char *symbols = is_upper ? "0123456789ABCDEF" : "0123456789abcdef";
	/* An explicit precision of zero prints nothing for zero. */
	if (value || format->precision != 0) {
		for (unsigned long long rest = value;; rest /= base) {
			digits[--at] = symbols[rest % base];
			if (rest < base)
				break;
		}
	}
	const char *prefix = is_negative ? "-" : format->has_plus ? "+" : format->has_space ? " " : "";
	if (format->is_alternate && base == 16 && value != 0)
		prefix = is_upper ? "0X" : "0x";
	if (format->is_alternate && base == 8 && digits[at] != '0')
		digits[--at] = '0';
	put_number(output, format, prefix, digits + at);
}

/* Fixed-point notation. Large numbers lose digits, which apps here never print. */
static void put_double(struct output *output, struct format format, double value)
{
	int precision = format.precision < 0 ? 6 : format.precision > 9 ? 9 : format.precision;
	bool is_negative = value < 0;
	if (is_negative)
		value = -value;
	unsigned long long scale = 1;
	for (int i = 0; i < precision; i++)
		scale *= 10;
	unsigned long long scaled = (unsigned long long)(value * (double)scale + 0.5);
	char digits[48];
	int length = snprintf(digits, sizeof(digits), "%llu", scaled / scale);
	if (precision > 0)
		snprintf(digits + length, sizeof(digits) - length, ".%0*llu", precision, scaled % scale);
	format.precision = -1;
	put_number(output, &format, is_negative ? "-" : format.has_plus ? "+" : "", digits);
}

static void put_text(struct output *output, const struct format *format, const char *text)
{
	if (!text)
		text = "(null)";
	int length = (int)(format->precision >= 0 ? strnlen(text, (size_t)format->precision) : strlen(text));
	if (!format->is_left)
		put_repeated(output, ' ', format->width - length);
	for (int i = 0; i < length; i++)
		put(output, text[i]);
	if (format->is_left)
		put_repeated(output, ' ', format->width - length);
}

enum size_modifier { SIZE_INT, SIZE_CHAR, SIZE_SHORT, SIZE_LONG, SIZE_LONG_LONG, SIZE_SIZE };

static const char *read_flags(const char *at, struct format *format, va_list *arguments)
{
	for (;; at++) {
		if (*at == '-')
			format->is_left = true;
		else if (*at == '+')
			format->has_plus = true;
		else if (*at == ' ')
			format->has_space = true;
		else if (*at == '0')
			format->has_zeros = true;
		else if (*at == '#')
			format->is_alternate = true;
		else
			break;
	}
	if (*at == '*') {
		format->width = va_arg(*arguments, int);
		if (format->width < 0)
			format->is_left = true, format->width = -format->width;
		at++;
	} else {
		for (; isdigit((unsigned char)*at); at++)
			format->width = format->width * 10 + (*at - '0');
	}
	format->precision = -1;
	if (*at == '.') {
		at++;
		format->precision = 0;
		if (*at == '*') {
			format->precision = va_arg(*arguments, int);
			at++;
		} else {
			for (; isdigit((unsigned char)*at); at++)
				format->precision = format->precision * 10 + (*at - '0');
		}
	}
	return at;
}

static const char *read_size(const char *at, enum size_modifier *size)
{
	*size = SIZE_INT;
	if (at[0] == 'h')
		return *size = at[1] == 'h' ? SIZE_CHAR : SIZE_SHORT, at + 1 + (at[1] == 'h');
	if (at[0] == 'l')
		return *size = at[1] == 'l' ? SIZE_LONG_LONG : SIZE_LONG, at + 1 + (at[1] == 'l');
	if (at[0] == 'z' || at[0] == 't' || at[0] == 'j')
		return *size = SIZE_SIZE, at + 1;
	if (at[0] == 'L')
		return at + 1;
	return at;
}

static long long signed_argument(va_list *arguments, enum size_modifier size)
{
	switch (size) {
	case SIZE_LONG:
	case SIZE_SIZE:
		return va_arg(*arguments, long);
	case SIZE_LONG_LONG:
		return va_arg(*arguments, long long);
	case SIZE_CHAR:
		return (signed char)va_arg(*arguments, int);
	case SIZE_SHORT:
		return (short)va_arg(*arguments, int);
	default:
		return va_arg(*arguments, int);
	}
}

static unsigned long long unsigned_argument(va_list *arguments, enum size_modifier size)
{
	switch (size) {
	case SIZE_LONG:
	case SIZE_SIZE:
		return va_arg(*arguments, unsigned long);
	case SIZE_LONG_LONG:
		return va_arg(*arguments, unsigned long long);
	case SIZE_CHAR:
		return (unsigned char)va_arg(*arguments, unsigned int);
	case SIZE_SHORT:
		return (unsigned short)va_arg(*arguments, unsigned int);
	default:
		return va_arg(*arguments, unsigned int);
	}
}

int vsnprintf(char *buffer, size_t size, const char *text, va_list original)
{
	struct output output = { .buffer = buffer, .size = size };
	va_list arguments;
	va_copy(arguments, original);
	for (const char *at = text; *at; at++) {
		if (*at != '%') {
			put(&output, *at);
			continue;
		}
		struct format format = { 0 };
		enum size_modifier size_modifier;
		at = read_size(read_flags(at + 1, &format, &arguments), &size_modifier);
		switch (*at) {
		case 'd':
		case 'i': {
			long long value = signed_argument(&arguments, size_modifier);
			unsigned long long magnitude = value < 0 ? -(unsigned long long)value : (unsigned long long)value;
			put_integer(&output, &format, magnitude, value < 0, 10, false);
			break;
		}
		case 'u':
			put_integer(&output, &format, unsigned_argument(&arguments, size_modifier), false, 10, false);
			break;
		case 'x':
		case 'X':
			put_integer(&output, &format, unsigned_argument(&arguments, size_modifier), false, 16, *at == 'X');
			break;
		case 'o':
			put_integer(&output, &format, unsigned_argument(&arguments, size_modifier), false, 8, false);
			break;
		case 'p':
			format.is_alternate = true;
			put_integer(&output, &format, (uintptr_t)va_arg(arguments, void *), false, 16, false);
			break;
		case 'c': {
			char character[2] = { (char)va_arg(arguments, int), 0 };
			format.precision = -1;
			put_text(&output, &format, character);
			break;
		}
		case 's':
			put_text(&output, &format, va_arg(arguments, const char *));
			break;
		case 'f':
		case 'F':
		case 'g':
		case 'G':
		case 'e':
		case 'E':
			put_double(&output, format, va_arg(arguments, double));
			break;
		case '%':
			put(&output, '%');
			break;
		default:
			/* An unknown conversion, or the text ended inside one. */
			va_end(arguments);
			if (size)
				buffer[output.length < size ? output.length : size - 1] = 0;
			return *at ? (int)output.length : -1;
		}
	}
	va_end(arguments);
	if (size)
		buffer[output.length < size ? output.length : size - 1] = 0;
	return (int)output.length;
}

int snprintf(char *buffer, size_t size, const char *format, ...)
{
	va_list arguments;
	va_start(arguments, format);
	int length = vsnprintf(buffer, size, format, arguments);
	va_end(arguments);
	return length;
}

int vsprintf(char *buffer, const char *format, va_list arguments)
{
	return vsnprintf(buffer, SIZE_MAX, format, arguments);
}

int sprintf(char *buffer, const char *format, ...)
{
	va_list arguments;
	va_start(arguments, format);
	int length = vsprintf(buffer, format, arguments);
	va_end(arguments);
	return length;
}

int vfprintf(FILE *file, const char *format, va_list arguments)
{
	char small[256];
	int length = vsnprintf(small, sizeof(small), format, arguments);
	if (length < 0)
		return length;
	char *text = (size_t)length < sizeof(small) ? small : malloc((size_t)length + 1);
	if (text != small)
		vsnprintf(text, (size_t)length + 1, format, arguments);
	size_t written = fwrite(text, 1, (size_t)length, file);
	if (text != small)
		free(text);
	return written == (size_t)length ? length : -1;
}

int fprintf(FILE *file, const char *format, ...)
{
	va_list arguments;
	va_start(arguments, format);
	int length = vfprintf(file, format, arguments);
	va_end(arguments);
	return length;
}

int vprintf(const char *format, va_list arguments)
{
	return vfprintf(stdout, format, arguments);
}

int printf(const char *format, ...)
{
	va_list arguments;
	va_start(arguments, format);
	int length = vfprintf(stdout, format, arguments);
	va_end(arguments);
	return length;
}

/* Reading files */

static const char *base_name(const char *path)
{
	const char *name = path;
	for (const char *at = path; *at; at++) {
		if (*at == '/' || *at == '\\')
			name = at + 1;
	}
	return name;
}

/* Paths lose their folders: an app's files are all in one place. */
FILE *fopen(const char *path, const char *mode)
{
	if (strchr(mode, 'w') || strchr(mode, 'a') || strchr(mode, '+')) {
		errno = EROFS;
		return NULL;
	}
	size_t size;
	const uint8_t *data = platform_file(base_name(path), &size);
	if (!data) {
		errno = ENOENT;
		return NULL;
	}
	FILE *file = malloc(sizeof(*file));
	*file = (FILE){ .data = data, .size = size };
	return file;
}

int fclose(FILE *file)
{
	if (file != stdin && file != stdout && file != stderr)
		free(file);
	return 0;
}

size_t fread(void *buffer, size_t size, size_t count, FILE *file)
{
	if (size == 0 || file->is_console)
		return 0;
	size_t available = (file->size - file->position) / size;
	if (count > available) {
		count = available;
		file->is_at_end = true;
	}
	memcpy(buffer, file->data + file->position, count * size);
	file->position += count * size;
	return count;
}

int fgetc(FILE *file)
{
	unsigned char byte;
	return fread(&byte, 1, 1, file) ? byte : EOF;
}

char *fgets(char *buffer, int size, FILE *file)
{
	int length = 0;
	while (length < size - 1) {
		int character = fgetc(file);
		if (character == EOF)
			break;
		buffer[length++] = (char)character;
		if (character == '\n')
			break;
	}
	if (length == 0)
		return NULL;
	buffer[length] = 0;
	return buffer;
}

int fseek(FILE *file, long offset, int whence)
{
	long base = whence == SEEK_CUR ? (long)file->position : whence == SEEK_END ? (long)file->size : 0;
	if (file->is_console || base + offset < 0) {
		errno = EINVAL;
		return -1;
	}
	file->position = (size_t)(base + offset);
	file->is_at_end = false;
	return 0;
}

long ftell(FILE *file)
{
	return (long)file->position;
}

int feof(FILE *file)
{
	return file->is_at_end;
}

int ferror(FILE *file)
{
	return 0;
}

int remove(const char *name)
{
	errno = EROFS;
	return -1;
}

int rename(const char *from, const char *to)
{
	errno = EROFS;
	return -1;
}

/* Files here are always in memory and end in a zero, so they are scanned as text. */
int fscanf(FILE *file, const char *format, ...)
{
	if (!file->data || file->position >= file->size)
		return EOF;
	va_list arguments;
	va_start(arguments, format);
	size_t used;
	int stored = libc_scan((const char *)file->data + file->position, format, arguments, &used);
	va_end(arguments);
	file->position += used;
	return stored;
}
