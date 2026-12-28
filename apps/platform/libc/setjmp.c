/* setjmp() and longjmp() for x86-64, with the System V calling convention that apps use. */

#include <setjmp.h>

__attribute__((naked)) int setjmp(jmp_buf environment)
{
	__asm__(
		"mov %rbx, 0(%rdi)\n"
		"mov %rbp, 8(%rdi)\n"
		"mov %r12, 16(%rdi)\n"
		"mov %r13, 24(%rdi)\n"
		"mov %r14, 32(%rdi)\n"
		"mov %r15, 40(%rdi)\n"
		"lea 8(%rsp), %rdx\n" /* the stack pointer after setjmp() returns */
		"mov %rdx, 48(%rdi)\n"
		"mov (%rsp), %rdx\n" /* where it returns to */
		"mov %rdx, 56(%rdi)\n"
		"xor %eax, %eax\n"
		"ret\n");
}

__attribute__((naked)) void longjmp(jmp_buf environment, int value)
{
	__asm__(
		/* setjmp() returns 1 when asked to return 0. */
		"mov %esi, %eax\n"
		"test %eax, %eax\n"
		"jnz 1f\n"
		"inc %eax\n"
		"1:\n"
		"mov 0(%rdi), %rbx\n"
		"mov 8(%rdi), %rbp\n"
		"mov 16(%rdi), %r12\n"
		"mov 24(%rdi), %r13\n"
		"mov 32(%rdi), %r14\n"
		"mov 40(%rdi), %r15\n"
		"mov 48(%rdi), %rsp\n"
		"jmp *56(%rdi)\n");
}
