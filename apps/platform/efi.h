/* The parts of the UEFI specification (version 2.10) that the platform uses, written out here so
 * that building needs no UEFI headers. Function pointers that Boot-Anything never calls are kept as
 * plain pointers, only to hold their place in each table. */

#ifndef BOOT_ANYTHING_EFI_H
#define BOOT_ANYTHING_EFI_H

#include <stdbool.h>
#include <stdint.h>

#define EFIAPI __attribute__((ms_abi))

typedef uint64_t EFI_STATUS;
typedef void *EFI_HANDLE;
typedef void *EFI_EVENT;
typedef uint16_t CHAR16;

#define EFI_ERROR_BIT (1ULL << 63)
#define EFI_SUCCESS 0
#define EFI_LOAD_ERROR (EFI_ERROR_BIT | 1)
#define EFI_UNSUPPORTED (EFI_ERROR_BIT | 3)
#define EFI_BUFFER_TOO_SMALL (EFI_ERROR_BIT | 5)
#define EFI_NOT_READY (EFI_ERROR_BIT | 6)
#define EFI_OUT_OF_RESOURCES (EFI_ERROR_BIT | 9)
#define EFI_NOT_FOUND (EFI_ERROR_BIT | 14)
#define EFI_ABORTED (EFI_ERROR_BIT | 21)

typedef struct {
	uint32_t data1;
	uint16_t data2;
	uint16_t data3;
	uint8_t data4[8];
} EFI_GUID;

typedef struct {
	uint64_t signature;
	uint32_t revision;
	uint32_t header_size;
	uint32_t crc32;
	uint32_t reserved;
} EFI_TABLE_HEADER;

/* Keyboard */

typedef struct {
	uint16_t scan_code;
	CHAR16 unicode_char;
} EFI_INPUT_KEY;

#define EFI_SHIFT_STATE_VALID 0x80000000u
#define EFI_RIGHT_SHIFT_PRESSED 0x00000001u
#define EFI_LEFT_SHIFT_PRESSED 0x00000002u
#define EFI_RIGHT_CONTROL_PRESSED 0x00000004u
#define EFI_LEFT_CONTROL_PRESSED 0x00000008u
#define EFI_RIGHT_ALT_PRESSED 0x00000010u
#define EFI_LEFT_ALT_PRESSED 0x00000020u
#define EFI_TOGGLE_STATE_VALID 0x80u
#define EFI_KEY_STATE_EXPOSED 0x40u

typedef struct {
	uint32_t key_shift_state;
	uint8_t key_toggle_state;
} EFI_KEY_STATE;

typedef struct {
	EFI_INPUT_KEY key;
	EFI_KEY_STATE key_state;
} EFI_KEY_DATA;

typedef struct EFI_SIMPLE_TEXT_INPUT_PROTOCOL {
	EFI_STATUS (EFIAPI *reset)(struct EFI_SIMPLE_TEXT_INPUT_PROTOCOL *self, bool extended);
	EFI_STATUS (EFIAPI *read_key_stroke)(struct EFI_SIMPLE_TEXT_INPUT_PROTOCOL *self, EFI_INPUT_KEY *key);
	EFI_EVENT wait_for_key;
} EFI_SIMPLE_TEXT_INPUT_PROTOCOL;

typedef struct EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL {
	EFI_STATUS (EFIAPI *reset)(struct EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL *self, bool extended);
	EFI_STATUS (EFIAPI *read_key_stroke_ex)(struct EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL *self, EFI_KEY_DATA *key);
	EFI_EVENT wait_for_key_ex;
	EFI_STATUS (EFIAPI *set_state)(struct EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL *self, uint8_t *toggle_state);
	void *register_key_notify;
	void *unregister_key_notify;
} EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL;

#define EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL_GUID \
	{ 0xdd9e7534, 0x7762, 0x4698, { 0x8c, 0x14, 0xf5, 0x85, 0x17, 0xa6, 0x25, 0xaa } }

/* Text */

typedef struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL {
	EFI_STATUS (EFIAPI *reset)(struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *self, bool extended);
	EFI_STATUS (EFIAPI *output_string)(struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *self, const CHAR16 *text);
	void *test_string;
	void *query_mode;
	void *set_mode;
	EFI_STATUS (EFIAPI *set_attribute)(struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *self, uint64_t attribute);
	EFI_STATUS (EFIAPI *clear_screen)(struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *self);
	void *set_cursor_position;
	EFI_STATUS (EFIAPI *enable_cursor)(struct EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *self, bool visible);
	void *mode;
} EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL;

#define EFI_WHITE_ON_BLACK 0x0f

/* Graphics */

typedef enum {
	PIXEL_RGB_RESERVED_8BIT,
	PIXEL_BGR_RESERVED_8BIT,
	PIXEL_BIT_MASK,
	PIXEL_BLT_ONLY,
} EFI_GRAPHICS_PIXEL_FORMAT;

typedef struct {
	uint32_t version;
	uint32_t horizontal_resolution;
	uint32_t vertical_resolution;
	EFI_GRAPHICS_PIXEL_FORMAT pixel_format;
	uint32_t pixel_masks[4];
	uint32_t pixels_per_scan_line;
} EFI_GRAPHICS_OUTPUT_MODE_INFORMATION;

typedef struct {
	uint32_t max_mode;
	uint32_t mode;
	EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info;
	uint64_t size_of_info;
	uint64_t frame_buffer_base;
	uint64_t frame_buffer_size;
} EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE;

typedef enum {
	EFI_BLT_VIDEO_FILL,
	EFI_BLT_VIDEO_TO_BLT_BUFFER,
	EFI_BLT_BUFFER_TO_VIDEO,
	EFI_BLT_VIDEO_TO_VIDEO,
} EFI_GRAPHICS_OUTPUT_BLT_OPERATION;

typedef struct EFI_GRAPHICS_OUTPUT_PROTOCOL {
	EFI_STATUS (EFIAPI *query_mode)(struct EFI_GRAPHICS_OUTPUT_PROTOCOL *self, uint32_t mode,
					uint64_t *size, EFI_GRAPHICS_OUTPUT_MODE_INFORMATION **info);
	EFI_STATUS (EFIAPI *set_mode)(struct EFI_GRAPHICS_OUTPUT_PROTOCOL *self, uint32_t mode);
	/* The buffer holds pixels with blue in the lowest byte, which is 0x00RRGGBB in memory. */
	EFI_STATUS (EFIAPI *blt)(struct EFI_GRAPHICS_OUTPUT_PROTOCOL *self, uint32_t *buffer,
				 EFI_GRAPHICS_OUTPUT_BLT_OPERATION operation, uint64_t source_x, uint64_t source_y,
				 uint64_t destination_x, uint64_t destination_y, uint64_t width, uint64_t height,
				 uint64_t delta);
	EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *mode;
} EFI_GRAPHICS_OUTPUT_PROTOCOL;

#define EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID \
	{ 0x9042a9de, 0x23dc, 0x4a38, { 0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a } }

/* Files */

typedef struct {
	uint8_t type;
	uint8_t sub_type;
	uint8_t length[2];
} EFI_DEVICE_PATH_PROTOCOL;

#define DEVICE_PATH_MEDIA 0x04
#define DEVICE_PATH_MEDIA_FILE 0x04
#define DEVICE_PATH_END 0x7f

typedef struct EFI_FILE_PROTOCOL {
	uint64_t revision;
	EFI_STATUS (EFIAPI *open)(struct EFI_FILE_PROTOCOL *self, struct EFI_FILE_PROTOCOL **file,
				  const CHAR16 *name, uint64_t mode, uint64_t attributes);
	EFI_STATUS (EFIAPI *close)(struct EFI_FILE_PROTOCOL *self);
	void *delete_file;
	EFI_STATUS (EFIAPI *read)(struct EFI_FILE_PROTOCOL *self, uint64_t *size, void *buffer);
	void *write;
	void *get_position;
	void *set_position;
	EFI_STATUS (EFIAPI *get_info)(struct EFI_FILE_PROTOCOL *self, const EFI_GUID *type, uint64_t *size,
				      void *buffer);
	void *set_info;
	void *flush;
} EFI_FILE_PROTOCOL;

#define EFI_FILE_MODE_READ 1
#define EFI_FILE_DIRECTORY 0x10

typedef struct {
	uint64_t size;
	uint64_t file_size;
	uint64_t physical_size;
	uint8_t times[3][16];
	uint64_t attribute;
	CHAR16 file_name[];
} EFI_FILE_INFO;

#define EFI_FILE_INFO_GUID \
	{ 0x09576e92, 0x6d3f, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b } }

typedef struct EFI_SIMPLE_FILE_SYSTEM_PROTOCOL {
	uint64_t revision;
	EFI_STATUS (EFIAPI *open_volume)(struct EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *self, EFI_FILE_PROTOCOL **root);
} EFI_SIMPLE_FILE_SYSTEM_PROTOCOL;

#define EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID \
	{ 0x964e5b22, 0x6459, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b } }

typedef struct {
	uint32_t revision;
	EFI_HANDLE parent_handle;
	void *system_table;
	EFI_HANDLE device_handle;
	EFI_DEVICE_PATH_PROTOCOL *file_path;
	void *reserved;
	uint32_t load_options_size;
	void *load_options;
	void *image_base;
	uint64_t image_size;
	uint32_t image_code_type;
	uint32_t image_data_type;
	void *unload;
} EFI_LOADED_IMAGE_PROTOCOL;

#define EFI_LOADED_IMAGE_PROTOCOL_GUID \
	{ 0x5b1b31a1, 0x9562, 0x11d2, { 0x8e, 0x3f, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b } }

/* Boot services */

#define EFI_LOADER_DATA 2

typedef struct {
	EFI_TABLE_HEADER header;
	void *raise_tpl;
	void *restore_tpl;
	void *allocate_pages;
	void *free_pages;
	void *get_memory_map;
	EFI_STATUS (EFIAPI *allocate_pool)(uint32_t type, uint64_t size, void **memory);
	EFI_STATUS (EFIAPI *free_pool)(void *memory);
	void *create_event;
	void *set_timer;
	EFI_STATUS (EFIAPI *wait_for_event)(uint64_t count, EFI_EVENT *events, uint64_t *index);
	void *signal_event;
	void *close_event;
	void *check_event;
	void *install_protocol_interface;
	void *reinstall_protocol_interface;
	void *uninstall_protocol_interface;
	EFI_STATUS (EFIAPI *handle_protocol)(EFI_HANDLE handle, const EFI_GUID *protocol, void **interface);
	void *reserved;
	void *register_protocol_notify;
	void *locate_handle;
	void *locate_device_path;
	void *install_configuration_table;
	void *load_image;
	void *start_image;
	EFI_STATUS (EFIAPI *exit)(EFI_HANDLE image, EFI_STATUS status, uint64_t data_size, CHAR16 *data)
		__attribute__((noreturn));
	void *unload_image;
	void *exit_boot_services;
	void *get_next_monotonic_count;
	EFI_STATUS (EFIAPI *stall)(uint64_t microseconds);
	EFI_STATUS (EFIAPI *set_watchdog_timer)(uint64_t timeout_s, uint64_t code, uint64_t data_size,
						CHAR16 *data);
	void *connect_controller;
	void *disconnect_controller;
	void *open_protocol;
	void *close_protocol;
	void *open_protocol_information;
	void *protocols_per_handle;
	void *locate_handle_buffer;
	EFI_STATUS (EFIAPI *locate_protocol)(const EFI_GUID *protocol, void *registration, void **interface);
} EFI_BOOT_SERVICES;

typedef struct {
	EFI_TABLE_HEADER header;
	CHAR16 *firmware_vendor;
	uint32_t firmware_revision;
	EFI_HANDLE console_in_handle;
	EFI_SIMPLE_TEXT_INPUT_PROTOCOL *con_in;
	EFI_HANDLE console_out_handle;
	EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *con_out;
	EFI_HANDLE standard_error_handle;
	EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *std_err;
	void *runtime_services;
	EFI_BOOT_SERVICES *boot_services;
} EFI_SYSTEM_TABLE;

#endif /* BOOT_ANYTHING_EFI_H */
