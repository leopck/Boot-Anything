#include "games.h"

#include "platform.h"

static bool has_extension(const char *name, const char *extension)
{
	size_t length = 0, extension_length = 0;
	while (name[length])
		length++;
	while (extension[extension_length])
		extension_length++;
	if (length <= extension_length)
		return false;
	for (size_t i = 0; i < extension_length; i++) {
		char character = name[length - extension_length + i];
		if (character >= 'A' && character <= 'Z')
			character += 'a' - 'A';
		if (character != extension[i])
			return false;
	}
	return true;
}

static bool is_game(const char *name)
{
	return has_extension(name, ".gb") || has_extension(name, ".gbc");
}

/* The file name without its extension, with underscores as spaces. */
static void make_title(char *title, const char *file)
{
	size_t length = 0, end = 0;
	for (; file[length] && length < TITLE_CAPACITY - 1; length++) {
		title[length] = file[length] == '_' ? ' ' : file[length];
		if (file[length] == '.')
			end = length;
	}
	title[end ? end : length] = 0;
}

struct games find_games(void)
{
	size_t file_count;
	const char *const *files = platform_list_files(&file_count);
	struct games games = { .list = platform_allocate((file_count + 1) * sizeof(struct game)) };
	for (size_t i = 0; i < file_count; i++) {
		if (!is_game(files[i]))
			continue;
		struct game *game = &games.list[games.count++];
		game->file = files[i];
		make_title(game->title, files[i]);
	}
	return games;
}
