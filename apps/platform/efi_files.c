/* Files that come along with the app, read from the folder that the app itself was loaded from.
 *
 * Started from a USB stick, that is the app's folder on the stick. Started by iPXE, it is iPXE's
 * own file system, which holds every file that the boot script downloaded with `initrd` or
 * `imgfetch`, under the name given with --name. Both are read through the same protocol. */

#include "efi_platform.h"

#define CHUNK_BYTES (4u << 20)
#define FIRST_ENTRY_BYTES 512

static const EFI_GUID LOADED_IMAGE_GUID = EFI_LOADED_IMAGE_PROTOCOL_GUID;
static const EFI_GUID FILE_SYSTEM_GUID = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
static const EFI_GUID FILE_INFO_GUID = EFI_FILE_INFO_GUID;

struct loaded_file {
	struct loaded_file *next;
	const char *name;
	const uint8_t *data;
	size_t size;
};

static struct loaded_file *loaded_files;
static const char **names;
static size_t name_count;

static size_t text_length(const CHAR16 *text)
{
	size_t length = 0;
	while (text[length])
		length++;
	return length;
}

static unsigned int lower(unsigned int character)
{
	return character >= 'A' && character <= 'Z' ? character + 32 : character;
}

/* File systems on USB sticks and iPXE both ignore case in names. */
static int compare_names(const char *a, const char *b)
{
	for (;; a++, b++) {
		int difference = (int)lower((uint8_t)*a) - (int)lower((uint8_t)*b);
		if (difference || !*a)
			return difference;
	}
}

static EFI_LOADED_IMAGE_PROTOCOL *loaded_image(void)
{
	void *image;
	if (efi_boot->handle_protocol(efi_image, &LOADED_IMAGE_GUID, &image) != EFI_SUCCESS)
		return NULL;
	return image;
}

/* The app's own path, such as \EFI\BOOT\BOOTX64.EFI, from the file parts of its device path. */
static CHAR16 *app_path(void)
{
	EFI_LOADED_IMAGE_PROTOCOL *image = loaded_image();
	size_t capacity = 1;
	const uint8_t *node;
	for (node = image ? (const uint8_t *)image->file_path : NULL; node && node[0] != DEVICE_PATH_END;
	     node += node[2] | node[3] << 8) {
		if (node[0] == DEVICE_PATH_MEDIA && node[1] == DEVICE_PATH_MEDIA_FILE)
			capacity += (size_t)(node[2] | node[3] << 8) / 2 + 1;
	}
	CHAR16 *path = platform_allocate(capacity * sizeof(CHAR16));
	size_t length = 0;
	for (node = image ? (const uint8_t *)image->file_path : NULL; node && node[0] != DEVICE_PATH_END;
	     node += node[2] | node[3] << 8) {
		if (node[0] != DEVICE_PATH_MEDIA || node[1] != DEVICE_PATH_MEDIA_FILE)
			continue;
		/* Device paths are packed, so the text may not be aligned. */
		size_t characters = (size_t)((node[2] | node[3] << 8) - 4) / 2;
		CHAR16 part[characters + 1];
		memcpy(part, node + 4, characters * 2);
		part[characters] = 0;
		size_t part_length = text_length(part);
		if (length && path[length - 1] != '\\' && part_length && part[0] != '\\')
			path[length++] = '\\';
		memcpy(path + length, part, part_length * 2);
		length += part_length;
	}
	path[length] = 0;
	return path;
}

/* The position after the last backslash in a path. */
static size_t folder_length(const CHAR16 *path)
{
	size_t end = 0;
	for (size_t i = 0; path[i]; i++) {
		if (path[i] == '\\')
			end = i + 1;
	}
	return end;
}

static EFI_FILE_PROTOCOL *open_root(void)
{
	EFI_LOADED_IMAGE_PROTOCOL *image = loaded_image();
	void *file_system;
	EFI_FILE_PROTOCOL *root;
	if (!image || efi_boot->handle_protocol(image->device_handle, &FILE_SYSTEM_GUID, &file_system) != EFI_SUCCESS)
		return NULL;
	EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *volume = file_system;
	if (volume->open_volume(volume, &root) != EFI_SUCCESS)
		return NULL;
	return root;
}

/* Opens a file or folder in the app's folder; an empty name opens the folder itself. */
static EFI_FILE_PROTOCOL *open_beside_app(const char *name)
{
	EFI_FILE_PROTOCOL *root = open_root();
	if (!root)
		return NULL;
	CHAR16 *path = app_path();
	CHAR16 *wide_name = efi_text(name);
	size_t folder = folder_length(path);
	size_t name_length = text_length(wide_name);
	CHAR16 *full = platform_allocate((folder + name_length + 2) * sizeof(CHAR16));
	full[0] = '\\';
	memcpy(full + 1, path[0] == '\\' ? path + 1 : path, (folder - (folder && path[0] == '\\')) * 2);
	memcpy(full + text_length(full), wide_name, name_length * 2);
	/* A folder is opened without the backslash at its end. */
	size_t full_length = text_length(full);
	if (full_length > 1 && full[full_length - 1] == '\\')
		full[full_length - 1] = 0;
	EFI_FILE_PROTOCOL *file = NULL;
	if (root->open(root, &file, full, EFI_FILE_MODE_READ, 0) != EFI_SUCCESS)
		file = NULL;
	root->close(root);
	platform_free(full);
	platform_free(wide_name);
	platform_free(path);
	return file;
}

static EFI_FILE_INFO *file_info(EFI_FILE_PROTOCOL *file)
{
	uint64_t size = 0;
	if (file->get_info(file, &FILE_INFO_GUID, &size, NULL) != EFI_BUFFER_TOO_SMALL)
		return NULL;
	EFI_FILE_INFO *info = platform_allocate(size);
	if (file->get_info(file, &FILE_INFO_GUID, &size, info) == EFI_SUCCESS)
		return info;
	platform_free(info);
	return NULL;
}

static uint8_t *read_all(EFI_FILE_PROTOCOL *file, size_t *size)
{
	EFI_FILE_INFO *info = file_info(file);
	if (!info)
		return NULL;
	size_t total = info->file_size;
	platform_free(info);
	/* One more byte, so that text files end in a zero. */
	uint8_t *data = platform_allocate(total + 1);
	for (size_t done = 0; done < total;) {
		uint64_t chunk = total - done < CHUNK_BYTES ? total - done : CHUNK_BYTES;
		if (file->read(file, &chunk, data + done) != EFI_SUCCESS || chunk == 0) {
			platform_free(data);
			return NULL;
		}
		done += chunk;
	}
	*size = total;
	return data;
}

const uint8_t *platform_file(const char *name, size_t *size)
{
	for (struct loaded_file *file = loaded_files; file; file = file->next) {
		if (compare_names(file->name, name) == 0) {
			*size = file->size;
			return file->data;
		}
	}
	EFI_FILE_PROTOCOL *handle = open_beside_app(name);
	if (!handle)
		return NULL;
	size_t file_size = 0;
	uint8_t *data = read_all(handle, &file_size);
	handle->close(handle);
	if (!data)
		return NULL;
	struct loaded_file *file = platform_allocate(sizeof(*file));
	size_t name_length = 0;
	while (name[name_length])
		name_length++;
	char *copy = platform_allocate(name_length + 1);
	memcpy(copy, name, name_length);
	*file = (struct loaded_file){ .next = loaded_files, .name = copy, .data = data, .size = file_size };
	loaded_files = file;
	*size = file_size;
	return data;
}

/* The next entry of a folder, or NULL at its end. */
static EFI_FILE_INFO *next_entry(EFI_FILE_PROTOCOL *folder)
{
	uint64_t size = FIRST_ENTRY_BYTES;
	EFI_FILE_INFO *entry = platform_allocate(size);
	EFI_STATUS status = folder->read(folder, &size, entry);
	if (status == EFI_BUFFER_TOO_SMALL) {
		platform_free(entry);
		entry = platform_allocate(size);
		status = folder->read(folder, &size, entry);
	}
	if (status == EFI_SUCCESS && size > 0)
		return entry;
	platform_free(entry);
	return NULL;
}

static bool is_listed(const EFI_FILE_INFO *entry, const CHAR16 *app_name)
{
	if ((entry->attribute & EFI_FILE_DIRECTORY) || entry->file_name[0] == '.')
		return false;
	for (size_t i = 0;; i++) {
		if (lower(entry->file_name[i]) != lower(app_name[i]))
			return true;
		if (!app_name[i])
			return false;
	}
}

static void add_name(char *name, size_t *capacity)
{
	if (name_count == *capacity) {
		*capacity = *capacity ? *capacity * 2 : 16;
		const char **grown = platform_allocate(*capacity * sizeof(*grown));
		if (names) {
			memcpy(grown, names, name_count * sizeof(*grown));
			platform_free(names);
		}
		names = grown;
	}
	/* Insertion keeps the list sorted; folders hold few files. */
	size_t i = name_count++;
	for (; i > 0 && compare_names(names[i - 1], name) > 0; i--)
		names[i] = names[i - 1];
	names[i] = name;
}

const char *const *platform_list_files(size_t *count)
{
	if (!names) {
		EFI_FILE_PROTOCOL *folder = open_beside_app("");
		CHAR16 *path = app_path();
		const CHAR16 *app_name = path + folder_length(path);
		size_t capacity = 0;
		EFI_FILE_INFO *entry;
		while (folder && (entry = next_entry(folder))) {
			if (is_listed(entry, app_name))
				add_name(efi_utf8(entry->file_name), &capacity);
			platform_free(entry);
		}
		if (folder)
			folder->close(folder);
		platform_free(path);
		if (!names)
			names = platform_allocate(sizeof(*names));
	}
	*count = name_count;
	return names;
}
