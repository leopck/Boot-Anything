/* Starting and ending an app, memory, time and messages, on UEFI x86-64. */

#include "efi_platform.h"

EFI_HANDLE efi_image;
EFI_SYSTEM_TABLE *efi_system;
EFI_BOOT_SERVICES *efi_boot;

#define CR0_EM (1u << 2)
#define CR0_MP (1u << 1)
#define CR4_OSFXSR (1u << 9)
#define CR4_OSXMMEXCPT (1u << 10)
#define CALIBRATION_US 50000

/* Compilers call these four even when the code does not. */

void *memcpy(void *destination, const void *source, size_t length)
{
	void *start = destination;
	__asm__ volatile("rep movsb" : "+D"(destination), "+S"(source), "+c"(length) : : "memory");
	return start;
}

void *memset(void *destination, int value, size_t length)
{
	void *start = destination;
	__asm__ volatile("rep stosb" : "+D"(destination), "+c"(length) : "a"(value) : "memory");
	return start;
}

void *memmove(void *destination, const void *source, size_t length)
{
	if ((uintptr_t)destination - (uintptr_t)source >= length)
		return memcpy(destination, source, length);
	/* The areas overlap with the destination last, so copy backwards. */
	uint8_t *to = (uint8_t *)destination + length - 1;
	const uint8_t *from = (const uint8_t *)source + length - 1;
	__asm__ volatile("std; rep movsb; cld" : "+D"(to), "+S"(from), "+c"(length) : : "memory");
	return destination;
}

int memcmp(const void *first, const void *second, size_t length)
{
	const uint8_t *a = first, *b = second;
	for (size_t i = 0; i < length; i++) {
		if (a[i] != b[i])
			return a[i] - b[i];
	}
	return 0;
}

/* Memory. Every block is in one list, so that efi_leave() can give all of it back to the
 * firmware, which would otherwise keep it until the computer restarts. Blocks are aligned to
 * 16 bytes, which compilers assume for SSE. */

struct block {
	struct block *next;
	struct block *previous;
	void *pool;
	size_t size;
};

_Static_assert(sizeof(struct block) % 16 == 0, "blocks keep the alignment");
#define ALIGNMENT 16

static struct block *blocks;

void *platform_allocate(size_t size)
{
	void *pool;
	if (efi_boot->allocate_pool(EFI_LOADER_DATA, size + sizeof(struct block) + ALIGNMENT, &pool) != EFI_SUCCESS)
		platform_fail("This computer does not have enough memory for this app.");
	uintptr_t start = ((uintptr_t)pool + sizeof(struct block) + ALIGNMENT - 1) & ~(uintptr_t)(ALIGNMENT - 1);
	struct block *block = (struct block *)start - 1;
	*block = (struct block){ .next = blocks, .pool = pool, .size = size };
	if (blocks)
		blocks->previous = block;
	blocks = block;
	return memset(block + 1, 0, size);
}

void platform_free(void *memory)
{
	if (!memory)
		return;
	struct block *block = (struct block *)memory - 1;
	if (block->previous)
		block->previous->next = block->next;
	else
		blocks = block->next;
	if (block->next)
		block->next->previous = block->previous;
	efi_boot->free_pool(block->pool);
}

size_t efi_allocated_size(const void *memory)
{
	return ((const struct block *)memory - 1)->size;
}

void efi_free_all(void)
{
	while (blocks)
		platform_free(blocks + 1);
}

/* Time. The processor's time stamp counter, measured against the firmware's delay once. */

static uint64_t start_ticks;
static uint64_t ticks_per_ms;

static uint64_t ticks(void)
{
	uint32_t low, high;
	__asm__ volatile("rdtsc" : "=a"(low), "=d"(high));
	return (uint64_t)high << 32 | low;
}

static void calibrate_clock(void)
{
	uint64_t before = ticks();
	efi_boot->stall(CALIBRATION_US);
	ticks_per_ms = (ticks() - before) * 1000 / CALIBRATION_US;
	if (ticks_per_ms == 0)
		ticks_per_ms = 1;
	start_ticks = ticks();
}

uint64_t platform_milliseconds(void)
{
	return (ticks() - start_ticks) / ticks_per_ms;
}

void platform_sleep(unsigned int milliseconds)
{
	efi_boot->stall((uint64_t)milliseconds * 1000);
}

/* Text */

/* The next character of UTF-8 text. Characters beyond 16 bits, which UEFI cannot show, become '?'. */
static CHAR16 next_character(const uint8_t **text)
{
	const uint8_t *in = *text;
	if (*in < 0x80) {
		*text = in + 1;
		return *in;
	}
	if ((*in & 0xe0) == 0xc0 && (in[1] & 0xc0) == 0x80) {
		*text = in + 2;
		return (CHAR16)((in[0] & 0x1f) << 6 | (in[1] & 0x3f));
	}
	if ((*in & 0xf0) == 0xe0 && (in[1] & 0xc0) == 0x80 && (in[2] & 0xc0) == 0x80) {
		*text = in + 3;
		return (CHAR16)((in[0] & 0x0f) << 12 | (in[1] & 0x3f) << 6 | (in[2] & 0x3f));
	}
	for (in++; (*in & 0xc0) == 0x80; in++)
		;
	*text = in;
	return '?';
}

CHAR16 *efi_text(const char *text)
{
	size_t length = 0;
	while (text[length])
		length++;
	CHAR16 *wide = platform_allocate((length + 1) * sizeof(CHAR16));
	CHAR16 *out = wide;
	for (const uint8_t *in = (const uint8_t *)text; *in;)
		*out++ = next_character(&in);
	return wide;
}

char *efi_utf8(const CHAR16 *text)
{
	size_t length = 0;
	while (text[length])
		length++;
	uint8_t *utf8 = platform_allocate(length * 3 + 1);
	uint8_t *out = utf8;
	for (const CHAR16 *in = text; *in; in++) {
		if (*in < 0x80) {
			*out++ = (uint8_t)*in;
		} else if (*in < 0x800) {
			*out++ = (uint8_t)(0xc0 | *in >> 6);
			*out++ = (uint8_t)(0x80 | (*in & 0x3f));
		} else {
			*out++ = (uint8_t)(0xe0 | *in >> 12);
			*out++ = (uint8_t)(0x80 | (*in >> 6 & 0x3f));
			*out++ = (uint8_t)(0x80 | (*in & 0x3f));
		}
	}
	return (char *)utf8;
}

/* This allocates nothing, because it also reports that memory ran out. */
void efi_print(const char *text)
{
	CHAR16 buffer[128];
	size_t length = 0;
	for (const uint8_t *in = (const uint8_t *)text; *in || length;) {
		/* The console needs a carriage return before each line feed. */
		if (*in == '\n')
			buffer[length++] = '\r';
		if (*in)
			buffer[length++] = next_character(&in);
		if (!*in || length >= sizeof(buffer) / sizeof(buffer[0]) - 2) {
			buffer[length] = 0;
			efi_system->con_out->output_string(efi_system->con_out, buffer);
			length = 0;
		}
	}
}

static void wait_for_key(void)
{
	EFI_SIMPLE_TEXT_INPUT_PROTOCOL *input = efi_system->con_in;
	EFI_INPUT_KEY key;
	uint64_t index;
	input->reset(input, false);
	efi_boot->wait_for_event(1, &input->wait_for_key, &index);
	input->read_key_stroke(input, &key);
}

void platform_fail(const char *message)
{
	EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *output = efi_system->con_out;
	output->set_attribute(output, EFI_WHITE_ON_BLACK);
	output->clear_screen(output);
	efi_print(message);
	efi_print("\n\nPress a key to return to the boot menu.\n");
	wait_for_key();
	/* The person has read the message, so whatever started the app need not show another one. */
	efi_leave(EFI_SUCCESS);
}

/* Starting and ending */

void efi_leave(EFI_STATUS status)
{
	efi_free_all();
	efi_system->con_out->clear_screen(efi_system->con_out);
	efi_boot->exit(efi_image, status, 0, NULL);
}

/* UEFI starts programs with SSE on, as its specification requires. Some programs that start
 * others do turn it off, so turn it back on if needed. This must not use SSE itself. */
__attribute__((target("general-regs-only"))) static void enable_sse(void)
{
	uint64_t cr0, cr4;
	__asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
	if (cr4 & CR4_OSFXSR)
		return;
	__asm__ volatile("mov %%cr0, %0" : "=r"(cr0));
	cr0 = (cr0 & ~(uint64_t)CR0_EM) | CR0_MP;
	cr4 |= CR4_OSFXSR | CR4_OSXMMEXCPT;
	__asm__ volatile("mov %0, %%cr0" : : "r"(cr0));
	__asm__ volatile("mov %0, %%cr4" : : "r"(cr4));
}

__attribute__((noinline)) static void run(EFI_HANDLE image, EFI_SYSTEM_TABLE *system)
{
	efi_image = image;
	efi_system = system;
	efi_boot = system->boot_services;
	/* Firmware restarts the computer after five minutes unless a started program says otherwise. */
	efi_boot->set_watchdog_timer(0, 0, 0, NULL);
	calibrate_clock();
	efi_input_open();
	app_main();
	efi_leave(EFI_SUCCESS);
}

__attribute__((target("general-regs-only"))) EFI_STATUS EFIAPI efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *system)
{
	enable_sse();
	run(image, system);
	return EFI_SUCCESS;
}
