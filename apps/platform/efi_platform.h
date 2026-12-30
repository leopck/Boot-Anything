/* What the parts of the UEFI platform share with each other. Apps use platform.h instead. */

#ifndef BOOT_ANYTHING_EFI_PLATFORM_H
#define BOOT_ANYTHING_EFI_PLATFORM_H

#include "efi.h"
#include "platform.h"

void *memcpy(void *destination, const void *source, size_t length);
void *memset(void *destination, int value, size_t length);
void *memmove(void *destination, const void *source, size_t length);
int memcmp(const void *first, const void *second, size_t length);

extern EFI_HANDLE efi_image;
extern EFI_SYSTEM_TABLE *efi_system;
extern EFI_BOOT_SERVICES *efi_boot;

/* Frees everything the app allocated, clears the screen and returns to whatever started the app:
 * the boot menu, or the firmware's boot manager. */
void efi_leave(EFI_STATUS status) __attribute__((noreturn));

void efi_input_open(void);

bool efi_screen_is_open(void);

/* Writes UTF-8 text on the firmware's text console. */
void efi_print(const char *text);

/* Converts between UTF-8 and UCS-2, which is what UEFI calls text. The result is allocated. */
CHAR16 *efi_text(const char *text);
char *efi_utf8(const CHAR16 *text);

void efi_free_all(void);

/* The size given to platform_allocate() for a block it returned. */
size_t efi_allocated_size(const void *memory);

#endif /* BOOT_ANYTHING_EFI_PLATFORM_H */
