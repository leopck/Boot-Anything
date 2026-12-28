/* Lays out an app for elf2efi.py: code, then data with the zeroed part last, each on its own
 * page. The first page is left free for the headers of the .efi file. */
ENTRY(efi_main)

SECTIONS
{
	. = 0x1000;
	.text : {
		*(.text .text.*)
	}

	. = ALIGN(0x1000);
	.data : {
		*(.rodata .rodata.*)
		*(.data.rel.ro .data.rel.ro.*)
		*(.got .got.plt)
		*(.data .data.*)
	}
	.bss : {
		*(.bss .bss.*)
		*(COMMON)
	}

	/* What the linker writes for a position-independent program. elf2efi.py reads the
	 * relocations from here; none of it is loaded. */
	. = ALIGN(0x1000);
	.rela.dyn : { *(.rela.*) }
	.dynamic : { *(.dynamic) }
	.dynsym : { *(.dynsym) }
	.dynstr : { *(.dynstr) }
	.hash : { *(.hash) }
	.gnu.hash : { *(.gnu.hash) }

	/DISCARD/ : {
		*(.comment)
		*(.note .note.*)
		*(.eh_frame .eh_frame_hdr)
		*(.interp)
	}
}
