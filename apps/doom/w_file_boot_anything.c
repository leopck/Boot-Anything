/* Doom's game file, used where the platform keeps it in memory. This takes the place of
 * doomgeneric's w_file_stdc.c, under the name that w_file.c looks for. As the file is "mapped",
 * Doom reads its pictures and levels in place instead of copying them. */

#include <string.h>

#include "platform.h"
#include "w_file.h"
#include "z_zone.h"

extern wad_file_class_t stdc_wad_file;

static const char *base_name(const char *path)
{
	const char *name = path;
	for (const char *at = path; *at; at++) {
		if (*at == '/' || *at == '\\')
			name = at + 1;
	}
	return name;
}

static wad_file_t *open_file(char *path)
{
	size_t size;
	const uint8_t *data = platform_file(base_name(path), &size);
	if (!data)
		return NULL;
	wad_file_t *file = Z_Malloc(sizeof(*file), PU_STATIC, 0);
	file->file_class = &stdc_wad_file;
	file->mapped = (byte *)data;
	file->length = (unsigned int)size;
	return file;
}

/* The platform keeps the file until the app ends. */
static void close_file(wad_file_t *file)
{
	Z_Free(file);
}

static size_t read_file(wad_file_t *file, unsigned int offset, void *buffer, size_t length)
{
	if (offset >= file->length)
		return 0;
	if (length > file->length - offset)
		length = file->length - offset;
	memcpy(buffer, file->mapped + offset, length);
	return length;
}

wad_file_class_t stdc_wad_file = { open_file, close_file, read_file };
