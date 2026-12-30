#ifndef BOOT_ANYTHING_SETJMP_H
#define BOOT_ANYTHING_SETJMP_H

/* rbx, rbp, r12 to r15, the stack pointer and the return address. */
typedef unsigned long long jmp_buf[8];

int setjmp(jmp_buf environment) __attribute__((returns_twice));
void longjmp(jmp_buf environment, int value) __attribute__((noreturn));

#endif
