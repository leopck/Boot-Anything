#include "text.h"

void text_clear(struct text *text)
{
	text->length = 0;
	text->chars[0] = '\0';
}

void text_add_char(struct text *text, char character)
{
	if (text->length + 1 >= TEXT_CAPACITY)
		return;
	text->chars[text->length++] = character;
	text->chars[text->length] = '\0';
}

void text_add(struct text *text, const char *more)
{
	while (*more)
		text_add_char(text, *(more++));
}

void text_add_padded(struct text *text, int64_t number, unsigned int digits)
{
	char reversed[24];
	unsigned int count = 0;
	uint64_t magnitude = number < 0 ? (uint64_t)0 - (uint64_t)number : (uint64_t)number;

	if (number < 0)
		text_add_char(text, '-');
	do {
		reversed[count++] = (char)('0' + magnitude % 10);
		magnitude /= 10;
	} while (magnitude);
	while (count < digits && count < sizeof(reversed))
		reversed[count++] = '0';
	while (count)
		text_add_char(text, reversed[--count]);
}

void text_add_int(struct text *text, int64_t number)
{
	text_add_padded(text, number, 1);
}

void text_add_money(struct text *text, int64_t dollars)
{
	uint64_t magnitude = dollars < 0 ? (uint64_t)0 - (uint64_t)dollars : (uint64_t)dollars;
	uint64_t group = 1;

	if (dollars < 0)
		text_add_char(text, '-');
	text_add_char(text, '$');
	while (magnitude / group >= 1000)
		group *= 1000;
	text_add_int(text, (int64_t)(magnitude / group));
	for (group /= 1000; group; group /= 1000) {
		text_add_char(text, ',');
		text_add_padded(text, (int64_t)(magnitude / group % 1000), 3);
	}
}

void text_add_time(struct text *text, int64_t milliseconds)
{
	int64_t hundredths = milliseconds / 10;

	text_add_int(text, hundredths / 6000);
	text_add_char(text, ':');
	text_add_padded(text, hundredths / 100 % 60, 2);
	text_add_char(text, '.');
	text_add_padded(text, hundredths % 100, 2);
}

void text_add_ordinal(struct text *text, int number)
{
	static const char *const endings[] = { "th", "st", "nd", "rd" };
	int last = number % 10;

	text_add_int(text, number);
	if (number % 100 / 10 == 1 || last > 3)
		last = 0;
	text_add(text, endings[last]);
}
