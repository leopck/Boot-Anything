#ifndef BOOT_ANYTHING_STDLIB_H
#define BOOT_ANYTHING_STDLIB_H

#include <stddef.h>

#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
#define RAND_MAX 0x7fffffff

void *malloc(size_t size);
void *calloc(size_t count, size_t size);
void *realloc(void *memory, size_t size);
void free(void *memory);

/* Ends the app and returns to the boot menu. */
void exit(int status) __attribute__((noreturn));
void abort(void) __attribute__((noreturn));
/* Apps get no environment, so this is always NULL. */
char *getenv(const char *name);

int atoi(const char *text);
long atol(const char *text);
double atof(const char *text);
long strtol(const char *text, char **end, int base);
unsigned long strtoul(const char *text, char **end, int base);
long long strtoll(const char *text, char **end, int base);
unsigned long long strtoull(const char *text, char **end, int base);
double strtod(const char *text, char **end);

int abs(int value);
long labs(long value);
int rand(void);
void srand(unsigned int seed);
void qsort(void *items, size_t count, size_t size, int (*compare)(const void *, const void *));

#endif
