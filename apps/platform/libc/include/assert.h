#ifndef BOOT_ANYTHING_ASSERT_H
#define BOOT_ANYTHING_ASSERT_H

void __boot_anything_assert_failed(const char *condition, const char *file, int line) __attribute__((noreturn));

#ifdef NDEBUG
#define assert(condition) ((void)0)
#else
#define assert(condition) \
	((condition) ? (void)0 : __boot_anything_assert_failed(#condition, __FILE__, __LINE__))
#endif

#endif
