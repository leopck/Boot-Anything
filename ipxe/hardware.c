/*
 * The "hardware" command: what is inside this computer, posted to Boot-Anything.
 *
 *   hardware [--timeout <ms>] <uri>
 *
 * reads SMBIOS (maker, model, BIOS, processors, memory modules), every whole disk that the
 * firmware offers through Block I/O, and every network adapter with Simple Network, and posts
 * them to <uri> as the form field "report". The report is plain text, one record per line:
 *
 *   boot-anything-hardware 1
 *   <record><TAB>key=value<TAB>key=value...
 *   end
 *
 * Records are system, board, bios, cpu, memory, disk, nic and probe. Values are printable
 * ASCII without tabs, at most VALUE_MAX characters. bootanything/hardware.py reads this format.
 *
 * Disks are only read, never written: the firmware's cached identify data, an NVMe Identify
 * and SMART log, an ATA SMART RETURN STATUS, and one read of the first 64 kB to tell a blank
 * disk from one with partitions. Every pass-through command has a timeout, USB disks are left
 * alone, and probing stops after PROBE_BUDGET_MS, so a slow or broken firmware delays the menu
 * by about a second at most.
 */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <limits.h>
#include <string.h>
#include <errno.h>
#include <getopt.h>
#include <byteswap.h>
#include <ipxe/command.h>
#include <ipxe/parseopt.h>
#include <ipxe/params.h>
#include <ipxe/image.h>
#include <ipxe/malloc.h>
#include <ipxe/timer.h>
#include <ipxe/uuid.h>
#include <ipxe/smbios.h>
#include <ipxe/netdevice.h>
#include <ipxe/efi/efi.h>
#include <ipxe/efi/Protocol/BlockIo.h>
#include <ipxe/efi/Protocol/DevicePath.h>
#include <ipxe/efi/Protocol/PciIo.h>
#include <ipxe/efi/Protocol/SimpleNetwork.h>
#include <ipxe/hardware.h>
#include <usr/imgmgmt.h>

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

/** Largest report; bootanything/hardware.py accepts up to 32 kB */
#define REPORT_MAX 16384

/** Longest value, in characters */
#define VALUE_MAX 64

/** Time for probing disks, after which only their sizes are listed */
#define PROBE_BUDGET_MS 1000

/** Timeout of one pass-through command, in 100 ns units: 0.3 s */
#define PASS_THRU_TIMEOUT 3000000ULL

/** Most disks, network adapters and SMBIOS structures of one type */
#define ITEMS_MAX 32

/** Bytes read from the start of each disk */
#define CONTENT_BYTES 65536

/** Default time for posting the report */
#define POST_TIMEOUT_MS 3000

/** Name of the parameter list that carries the report */
#define PARAMS_NAME "boot-anything-hardware"

/* SMBIOS structure types and offsets, from the SMBIOS 3.6 specification */
#define SMBIOS_BIOS 0
#define SMBIOS_SYSTEM 1
#define SMBIOS_BOARD 2
#define SMBIOS_PROCESSOR 4
#define SMBIOS_MEMORY_DEVICE 17

/* ATA and NVMe commands, all of which only read */
#define ATA_SMART 0xb0
#define ATA_SMART_RETURN_STATUS 0xda
#define ATA_IDENTIFY 0xec
#define NVME_GET_LOG_PAGE 0x02
#define NVME_IDENTIFY 0x06
#define NVME_IDENTIFY_CONTROLLER 1
#define NVME_LOG_HEALTH 0x02
#define NVME_ALL_NAMESPACES 0xffffffffUL

/** A report being written */
struct report {
	/** Text, always NUL-terminated */
	char text[REPORT_MAX];
	/** Length of text */
	size_t len;
	/** Start of the current record */
	size_t record;
	/** A record did not fit */
	int truncated;
};

/** A disk that is being described */
struct disk {
	/** Handle with Block I/O */
	EFI_HANDLE handle;
	/** Its device path */
	EFI_DEVICE_PATH_PROTOCOL *path;
	/** Last messaging node of the path, which names the bus */
	EFI_DEVICE_PATH_PROTOCOL *node;
	/** Block I/O */
	EFI_BLOCK_IO_PROTOCOL *block;
};

static EFI_GUID nvme_pass_thru_guid = EFI_NVME_PASS_THRU_GUID;
static EFI_GUID ata_pass_thru_guid = EFI_ATA_PASS_THRU_GUID;
static EFI_GUID disk_info_guid = EFI_DISK_INFO_GUID;
static EFI_GUID disk_info_ide_guid = EFI_DISK_INFO_IDE_GUID;
static EFI_GUID disk_info_ahci_guid = EFI_DISK_INFO_AHCI_GUID;
static EFI_GUID disk_info_scsi_guid = EFI_DISK_INFO_SCSI_GUID;
static EFI_GUID disk_info_usb_guid = EFI_DISK_INFO_USB_GUID;

/* Writing the report */

/**
 * Start a record
 *
 * @v report		Report
 * @v name		Record name
 */
static void record_start ( struct report *report, const char *name ) {
	report->record = report->len;
	report->len += snprintf ( report->text + report->len,
				  sizeof ( report->text ) - report->len,
				  "%s", name );
}

/**
 * Add text to the current record
 *
 * @v report		Report
 * @v format		Format string
 */
static void __attribute__ (( format ( printf, 2, 3 ) ))
record_add ( struct report *report, const char *format, ... ) {
	size_t room;
	va_list args;

	if ( report->len >= sizeof ( report->text ) )
		return;
	room = ( sizeof ( report->text ) - report->len );
	va_start ( args, format );
	report->len += vsnprintf ( report->text + report->len, room,
				   format, args );
	va_end ( args );
}

/**
 * Finish a record, or drop it if it did not fit
 *
 * @v report		Report
 */
static void record_end ( struct report *report ) {
	/* Keep room for the final "end" record */
	if ( ( report->len + 1 /* LF */ + 32 ) >= sizeof ( report->text ) ) {
		report->len = report->record;
		report->text[report->len] = '\0';
		report->truncated = 1;
		return;
	}
	report->text[report->len++] = '\n';
	report->text[report->len] = '\0';
}

/**
 * Add a text value: printable ASCII only, trimmed, at most VALUE_MAX characters
 *
 * @v report		Report
 * @v key		Key
 * @v value		Value, or NULL
 * @v len		Most bytes to look at
 */
static void field_text ( struct report *report, const char *key,
			 const char *value, size_t len ) {
	char clean[ VALUE_MAX + 1 ];
	size_t used = 0;
	size_t i;
	char c;

	if ( ! value )
		return;
	for ( i = 0 ; ( i < len ) && value[i] && ( used < VALUE_MAX ) ; i++ ) {
		c = value[i];
		if ( ( c < 0x20 ) || ( c > 0x7e ) )
			c = ' ';
		if ( ( c == ' ' ) && ( ( used == 0 ) ||
				       ( clean[ used - 1 ] == ' ' ) ) )
			continue;
		clean[used++] = c;
	}
	while ( used && ( clean[ used - 1 ] == ' ' ) )
		used--;
	clean[used] = '\0';
	if ( used )
		record_add ( report, "\t%s=%s", key, clean );
}

/**
 * Add a number
 *
 * @v report		Report
 * @v key		Key
 * @v value		Value
 */
static void field_number ( struct report *report, const char *key,
			   unsigned long long value ) {
	/* iPXE's printf has no unsigned conversions; counters never get this large */
	if ( value > LONG_MAX )
		value = LONG_MAX;
	record_add ( report, "\t%s=%ld", key, ( ( long ) value ) );
}

/* SMBIOS */

/**
 * Read a byte, word or dword of an SMBIOS structure
 *
 * @v structure		Structure
 * @v offset		Offset
 * @v size		Size in bytes
 * @ret value		Value, or 0 if the structure is too short
 */
static unsigned long smbios_number ( const struct smbios_header *structure,
				     size_t offset, size_t size ) {
	const uint8_t *bytes = ( ( const void * ) structure );
	unsigned long value = 0;

	if ( ( offset + size ) > structure->len )
		return 0;
	while ( size-- )
		value = ( ( value << 8 ) | bytes[ offset + size ] );
	return value;
}

/**
 * Add an SMBIOS string
 *
 * @v report		Report
 * @v key		Key
 * @v structure		Structure
 * @v offset		Offset of the string's index
 */
static void field_smbios ( struct report *report, const char *key,
			   const struct smbios_header *structure,
			   size_t offset ) {
	unsigned int index = smbios_number ( structure, offset, 1 );

	if ( index )
		field_text ( report, key, smbios_string ( structure, index ),
			     VALUE_MAX * 2 );
}

/**
 * Add the UUID of the system, unless it is blank
 *
 * @v report		Report
 * @v system		System information structure
 */
static void field_uuid ( struct report *report,
			 const struct smbios_header *system ) {
	union uuid uuid;
	unsigned int i;
	unsigned int ones = 0;
	unsigned int zeros = 0;

	if ( system->len < ( 0x08 + sizeof ( uuid ) ) )
		return;
	memcpy ( &uuid, ( ( ( const void * ) system ) + 0x08 ),
		 sizeof ( uuid ) );
	for ( i = 0 ; i < sizeof ( uuid ) ; i++ ) {
		ones += ( uuid.raw[i] == 0xff );
		zeros += ( uuid.raw[i] == 0x00 );
	}
	if ( ( ones == sizeof ( uuid ) ) || ( zeros == sizeof ( uuid ) ) )
		return;
	/* SMBIOS 2.6 and later store the first three fields little-endian */
	if ( smbios_version() >= SMBIOS_VERSION ( 2, 6 ) )
		uuid_mangle ( &uuid );
	field_text ( report, "uuid", uuid_ntoa ( &uuid ), VALUE_MAX );
}

/**
 * Describe the computer, its board and its firmware
 *
 * @v report		Report
 */
static void report_system ( struct report *report ) {
	const struct smbios_header *structure;

	if ( ( structure = smbios_structure ( SMBIOS_SYSTEM, 0 ) ) ) {
		record_start ( report, "system" );
		field_smbios ( report, "maker", structure, 0x04 );
		field_smbios ( report, "model", structure, 0x05 );
		field_smbios ( report, "version", structure, 0x06 );
		field_smbios ( report, "serial", structure, 0x07 );
		field_uuid ( report, structure );
		field_smbios ( report, "sku", structure, 0x19 );
		field_smbios ( report, "family", structure, 0x1a );
		record_end ( report );
	}
	if ( ( structure = smbios_structure ( SMBIOS_BOARD, 0 ) ) ) {
		record_start ( report, "board" );
		field_smbios ( report, "maker", structure, 0x04 );
		field_smbios ( report, "model", structure, 0x05 );
		field_smbios ( report, "serial", structure, 0x07 );
		record_end ( report );
	}
	if ( ( structure = smbios_structure ( SMBIOS_BIOS, 0 ) ) ) {
		record_start ( report, "bios" );
		field_smbios ( report, "vendor", structure, 0x04 );
		field_smbios ( report, "version", structure, 0x05 );
		field_smbios ( report, "date", structure, 0x08 );
		record_end ( report );
	}
}

/**
 * Describe the processors in populated sockets
 *
 * @v report		Report
 */
static void report_processors ( struct report *report ) {
	const struct smbios_header *cpu;
	unsigned long cores;
	unsigned long threads;
	unsigned int i;

	for ( i = 0 ; ( i < ITEMS_MAX ) &&
		      ( cpu = smbios_structure ( SMBIOS_PROCESSOR, i ) ) ; i++ ) {
		/* Bit 6 of the status: the socket is populated */
		if ( ! ( smbios_number ( cpu, 0x18, 1 ) & 0x40 ) )
			continue;
		cores = smbios_number ( cpu, 0x23, 1 );
		if ( cores == 0xff )
			cores = smbios_number ( cpu, 0x2a, 2 );
		threads = smbios_number ( cpu, 0x25, 1 );
		if ( threads == 0xff )
			threads = smbios_number ( cpu, 0x2e, 2 );
		record_start ( report, "cpu" );
		field_smbios ( report, "socket", cpu, 0x04 );
		field_smbios ( report, "model", cpu, 0x10 );
		if ( cores )
			field_number ( report, "cores", cores );
		if ( threads )
			field_number ( report, "threads", threads );
		if ( smbios_number ( cpu, 0x14, 2 ) )
			field_number ( report, "max_mhz",
				       smbios_number ( cpu, 0x14, 2 ) );
		record_end ( report );
	}
}

/**
 * Size of a memory device
 *
 * @v memory		Memory device structure
 * @ret size_mb		Size in MB, 0 for an empty slot
 */
static unsigned long memory_size_mb ( const struct smbios_header *memory ) {
	unsigned long size = smbios_number ( memory, 0x0c, 2 );

	if ( size == 0xffff )
		return 0;
	if ( size == 0x7fff )
		return ( smbios_number ( memory, 0x1c, 4 ) & 0x7fffffffUL );
	if ( size & 0x8000 )
		return ( ( size & 0x7fff ) / 1024 );
	return size;
}

/**
 * Name of a memory type
 *
 * @v type		SMBIOS memory type
 * @ret name		Name, or NULL if not known
 */
static const char * memory_type_name ( unsigned int type ) {
	switch ( type ) {
	case 0x12: return "DDR";
	case 0x13: return "DDR2";
	case 0x18: return "DDR3";
	case 0x1a: return "DDR4";
	case 0x1b: return "LPDDR";
	case 0x1c: return "LPDDR2";
	case 0x1d: return "LPDDR3";
	case 0x1e: return "LPDDR4";
	case 0x22: return "DDR5";
	case 0x23: return "LPDDR5";
	default: return NULL;
	}
}

/**
 * Describe every memory slot; an empty slot has size_mb=0
 *
 * @v report		Report
 */
static void report_memory ( struct report *report ) {
	const struct smbios_header *memory;
	unsigned long speed;
	unsigned int i;

	for ( i = 0 ; ( i < ITEMS_MAX ) &&
		      ( memory = smbios_structure ( SMBIOS_MEMORY_DEVICE, i ) ) ;
	      i++ ) {
		record_start ( report, "memory" );
		field_smbios ( report, "slot", memory, 0x10 );
		field_smbios ( report, "bank", memory, 0x11 );
		field_number ( report, "size_mb", memory_size_mb ( memory ) );
		if ( memory_size_mb ( memory ) ) {
			field_text ( report, "type", memory_type_name (
				smbios_number ( memory, 0x12, 1 ) ), VALUE_MAX );
			speed = smbios_number ( memory, 0x15, 2 );
			if ( speed == 0xffff )
				speed = smbios_number ( memory, 0x54, 4 );
			if ( speed )
				field_number ( report, "speed_mts", speed );
			field_smbios ( report, "maker", memory, 0x17 );
			field_smbios ( report, "serial", memory, 0x18 );
			field_smbios ( report, "part", memory, 0x1a );
		}
		record_end ( report );
	}
}

/* Disks */

/**
 * Find the node of a device path that names the disk's bus
 *
 * @v path		Device path
 * @ret node		Last messaging node, or NULL
 */
static EFI_DEVICE_PATH_PROTOCOL *
messaging_node ( EFI_DEVICE_PATH_PROTOCOL *path ) {
	EFI_DEVICE_PATH_PROTOCOL *found = NULL;
	unsigned int len;
	unsigned int i;

	for ( i = 0 ; ( i < 64 ) && ( path->Type != END_DEVICE_PATH_TYPE ) ;
	      i++ ) {
		len = ( path->Length[0] | ( path->Length[1] << 8 ) );
		if ( len < sizeof ( *path ) )
			break;
		if ( path->Type == MESSAGING_DEVICE_PATH )
			found = path;
		path = ( ( ( void * ) path ) + len );
	}
	return found;
}

/**
 * Name of a disk's bus
 *
 * @v disk		Disk
 * @ret name		Name
 */
static const char * disk_bus ( struct disk *disk ) {
	if ( ! disk->node )
		return "other";
	switch ( disk->node->SubType ) {
	case MSG_NVME_NAMESPACE_DP: return "nvme";
	case MSG_SATA_DP: return "sata";
	case MSG_ATAPI_DP: return "ide";
	case MSG_SCSI_DP: return "scsi";
	case MSG_SASEX_DP: return "sas";
	case MSG_USB_DP:
	case MSG_USB_CLASS_DP:
	case MSG_USB_WWID_DP: return "usb";
	case MSG_SD_DP: return "sd";
	case MSG_EMMC_DP: return "emmc";
	case MSG_UFS_DP: return "ufs";
	default: return "other";
	}
}

/**
 * Find a protocol on the controller above a disk
 *
 * @v disk		Disk
 * @v protocol		Protocol GUID
 * @v interface		Protocol interface to fill in
 * @ret rc		Return status code
 */
static int controller_protocol ( struct disk *disk, EFI_GUID *protocol,
				 void **interface ) {
	EFI_BOOT_SERVICES *bs = efi_systab->BootServices;
	EFI_DEVICE_PATH_PROTOCOL *path = disk->path;
	EFI_HANDLE controller;
	EFI_STATUS efirc;

	if ( ( efirc = bs->LocateDevicePath ( protocol, &path,
					      &controller ) ) != 0 )
		return -EEFI ( efirc );
	return efi_open_untyped ( controller, protocol, interface );
}

/**
 * Allocate a buffer that suits a protocol's alignment
 *
 * @v len		Length
 * @v io_align		Alignment that the protocol asks for, 0 or 1 for none
 * @ret buffer		Zeroed buffer, or NULL
 */
static void * aligned_buffer ( size_t len, unsigned int io_align ) {
	size_t align = ( ( io_align > 4096 ) ? io_align : 4096 );
	void *buffer;

	/* Ignore alignments that are not powers of two */
	if ( align & ( align - 1 ) )
		align = 4096;
	buffer = malloc_phys ( len, align );
	if ( buffer )
		memset ( buffer, 0, len );
	return buffer;
}

/**
 * Add an ATA identify string, which stores two characters per word, swapped
 *
 * @v report		Report
 * @v key		Key
 * @v identify		Identify data
 * @v word		First word
 * @v words		Number of words
 */
static void field_ata_string ( struct report *report, const char *key,
			       const uint16_t *identify, unsigned int word,
			       unsigned int words ) {
	char text[ VALUE_MAX ];
	unsigned int i;

	for ( i = 0 ; ( i < words ) && ( ( 2 * i + 1 ) < sizeof ( text ) ) ;
	      i++ ) {
		text[ 2 * i ] = ( le16_to_cpu ( identify[ word + i ] ) >> 8 );
		text[ 2 * i + 1 ] = ( le16_to_cpu ( identify[ word + i ] ) &
				      0xff );
	}
	field_text ( report, key, text, ( 2 * i ) );
}

/**
 * Add model, serial number and kind from ATA identify data
 *
 * @v report		Report
 * @v identify		512 bytes of identify data
 */
static void report_ata_identify ( struct report *report,
				  const uint16_t *identify ) {
	unsigned int rotation = le16_to_cpu ( identify[217] );

	field_ata_string ( report, "model", identify, 27, 20 );
	field_ata_string ( report, "serial", identify, 10, 10 );
	field_ata_string ( report, "firmware", identify, 23, 4 );
	if ( rotation == 1 ) {
		field_text ( report, "media", "ssd", VALUE_MAX );
	} else if ( ( rotation >= 0x401 ) && ( rotation < 0xffff ) ) {
		field_text ( report, "media", "hdd", VALUE_MAX );
		field_number ( report, "rpm", rotation );
	}
}

/**
 * Ask an ATA disk whether SMART predicts a failure
 *
 * @v report		Report
 * @v disk		Disk
 * @v identify		Identify data
 */
static void report_ata_health ( struct report *report, struct disk *disk,
				const uint16_t *identify ) {
	SATA_DEVICE_PATH *sata = ( ( SATA_DEVICE_PATH * ) disk->node );
	EFI_ATA_PASS_THRU_PROTOCOL *ata;
	EFI_ATA_PASS_THRU_COMMAND_PACKET packet;
	struct {
		EFI_ATA_COMMAND_BLOCK acb;
		uint8_t pad[ 64 - sizeof ( EFI_ATA_COMMAND_BLOCK ) ];
		EFI_ATA_STATUS_BLOCK asb;
	} *blocks;
	EFI_STATUS efirc;

	/* Words 82 and 85, bit 0: SMART is supported and turned on */
	if ( ! ( le16_to_cpu ( identify[82] ) & le16_to_cpu ( identify[85] ) &
		 0x0001 ) ) {
		field_text ( report, "health", "unknown", VALUE_MAX );
		return;
	}
	if ( controller_protocol ( disk, &ata_pass_thru_guid,
				   ( ( void ** ) &ata ) ) != 0 )
		return;
	blocks = aligned_buffer ( sizeof ( *blocks ), ata->Mode->IoAlign );
	if ( ! blocks )
		return;
	blocks->acb.AtaCommand = ATA_SMART;
	blocks->acb.AtaFeatures = ATA_SMART_RETURN_STATUS;
	blocks->acb.AtaCylinderLow = 0x4f;
	blocks->acb.AtaCylinderHigh = 0xc2;
	memset ( &packet, 0, sizeof ( packet ) );
	packet.Acb = &blocks->acb;
	packet.Asb = &blocks->asb;
	packet.Timeout = PASS_THRU_TIMEOUT;
	packet.Protocol = EFI_ATA_PASS_THRU_PROTOCOL_ATA_NON_DATA;
	packet.Length = EFI_ATA_PASS_THRU_LENGTH_NO_DATA_TRANSFER;
	efirc = ata->PassThru ( ata, sata->HBAPortNumber,
				sata->PortMultiplierPortNumber, &packet, NULL );
	/* The disk answers 4f c2 when healthy, f4 2c when it expects to fail */
	if ( efirc != 0 ) {
		field_text ( report, "health", "unknown", VALUE_MAX );
	} else if ( ( blocks->asb.AtaCylinderLow == 0xf4 ) &&
		    ( blocks->asb.AtaCylinderHigh == 0x2c ) ) {
		field_text ( report, "health", "failing", VALUE_MAX );
	} else if ( ( blocks->asb.AtaCylinderLow == 0x4f ) &&
		    ( blocks->asb.AtaCylinderHigh == 0xc2 ) ) {
		field_text ( report, "health", "ok", VALUE_MAX );
	} else {
		field_text ( report, "health", "unknown", VALUE_MAX );
	}
	free_phys ( blocks, sizeof ( *blocks ) );
}

/**
 * Read IDENTIFY DEVICE through ATA pass-through
 *
 * @v disk		Disk
 * @v identify		512-byte buffer to fill in
 * @ret rc		Return status code
 */
static int ata_identify ( struct disk *disk, uint16_t *identify ) {
	SATA_DEVICE_PATH *sata = ( ( SATA_DEVICE_PATH * ) disk->node );
	EFI_ATA_PASS_THRU_PROTOCOL *ata;
	EFI_ATA_PASS_THRU_COMMAND_PACKET packet;
	struct {
		uint8_t data[512];
		EFI_ATA_COMMAND_BLOCK acb;
		uint8_t pad[ 64 - sizeof ( EFI_ATA_COMMAND_BLOCK ) ];
		EFI_ATA_STATUS_BLOCK asb;
	} *buffer;
	EFI_STATUS efirc;
	int rc;

	if ( ( rc = controller_protocol ( disk, &ata_pass_thru_guid,
					  ( ( void ** ) &ata ) ) ) != 0 )
		return rc;
	buffer = aligned_buffer ( sizeof ( *buffer ), ata->Mode->IoAlign );
	if ( ! buffer )
		return -ENOMEM;
	buffer->acb.AtaCommand = ATA_IDENTIFY;
	buffer->acb.AtaSectorCount = 1;
	memset ( &packet, 0, sizeof ( packet ) );
	packet.Acb = &buffer->acb;
	packet.Asb = &buffer->asb;
	packet.Timeout = PASS_THRU_TIMEOUT;
	packet.InDataBuffer = buffer->data;
	packet.InTransferLength = sizeof ( buffer->data );
	packet.Protocol = EFI_ATA_PASS_THRU_PROTOCOL_PIO_DATA_IN;
	packet.Length = ( EFI_ATA_PASS_THRU_LENGTH_BYTES |
			  EFI_ATA_PASS_THRU_LENGTH_SECTOR_COUNT );
	efirc = ata->PassThru ( ata, sata->HBAPortNumber,
				sata->PortMultiplierPortNumber, &packet, NULL );
	rc = ( efirc ? -EEFI ( efirc ) : 0 );
	if ( rc == 0 )
		memcpy ( identify, buffer->data, sizeof ( buffer->data ) );
	free_phys ( buffer, sizeof ( *buffer ) );
	return rc;
}

/**
 * Describe a SATA or IDE disk
 *
 * @v report		Report
 * @v disk		Disk
 */
static void report_ata ( struct report *report, struct disk *disk ) {
	EFI_DISK_INFO_PROTOCOL *info;
	uint16_t identify[256];
	UINT32 len = sizeof ( identify );
	int found;

	/* The firmware keeps the identify data it read; asking it sends nothing to the disk */
	found = ( ( efi_open ( disk->handle, &disk_info_guid, &info ) == 0 ) &&
		  ( ( memcmp ( &info->Interface, &disk_info_ahci_guid,
			       sizeof ( EFI_GUID ) ) == 0 ) ||
		    ( memcmp ( &info->Interface, &disk_info_ide_guid,
			       sizeof ( EFI_GUID ) ) == 0 ) ) &&
		  ( info->Identify ( info, identify, &len ) == 0 ) &&
		  ( len >= sizeof ( identify ) ) );
	if ( ( ! found ) && ( disk->node->SubType == MSG_SATA_DP ) )
		found = ( ata_identify ( disk, identify ) == 0 );
	if ( ! found )
		return;
	report_ata_identify ( report, identify );
	if ( disk->node->SubType == MSG_SATA_DP )
		report_ata_health ( report, disk, identify );
}

/**
 * Send an NVMe admin command that reads 4 kB
 *
 * @v nvme		NVMe pass-through
 * @v opcode		Opcode
 * @v nsid		Namespace
 * @v cdw10		Command dword 10
 * @v buffer		4 kB buffer
 * @ret rc		Return status code
 */
static int nvme_read_admin ( EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL *nvme,
			     unsigned int opcode, UINT32 nsid, UINT32 cdw10,
			     void *buffer ) {
	EFI_NVM_EXPRESS_PASS_THRU_COMMAND_PACKET packet;
	EFI_NVM_EXPRESS_COMMAND command;
	EFI_NVM_EXPRESS_COMPLETION completion;
	EFI_STATUS efirc;

	memset ( &command, 0, sizeof ( command ) );
	memset ( &completion, 0, sizeof ( completion ) );
	memset ( &packet, 0, sizeof ( packet ) );
	command.Cdw0 = opcode;
	command.Nsid = nsid;
	command.Cdw10 = cdw10;
	command.Flags = NVME_CDW10_VALID;
	packet.CommandTimeout = PASS_THRU_TIMEOUT;
	packet.TransferBuffer = buffer;
	packet.TransferLength = 4096;
	packet.QueueType = NVME_ADMIN_QUEUE;
	packet.NvmeCmd = &command;
	packet.NvmeCompletion = &completion;
	/* EDK2 refuses a command whose namespace differs from this argument */
	if ( ( efirc = nvme->PassThru ( nvme, nsid, &packet, NULL ) ) != 0 )
		return -EEFI ( efirc );
	return 0;
}

/**
 * Add a little-endian number of up to 8 bytes from a log page
 *
 * @v report		Report
 * @v key		Key
 * @v bytes		Log page
 * @v offset		Offset
 * @v size		Size in bytes; larger counters are cut to 8 bytes
 */
static void field_le ( struct report *report, const char *key,
		       const uint8_t *bytes, size_t offset, size_t size ) {
	unsigned long long value = 0;

	if ( size > 8 )
		size = 8;
	while ( size-- )
		value = ( ( value << 8 ) | bytes[ offset + size ] );
	field_number ( report, key, value );
}

/**
 * Describe an NVMe disk: its controller's identity and health log
 *
 * @v report		Report
 * @v disk		Disk
 */
static void report_nvme ( struct report *report, struct disk *disk ) {
	NVME_NAMESPACE_DEVICE_PATH *namespace =
		( ( NVME_NAMESPACE_DEVICE_PATH * ) disk->node );
	EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL *nvme;
	uint8_t *buffer;
	unsigned int kelvin;

	field_number ( report, "namespace", namespace->NamespaceId );
	if ( controller_protocol ( disk, &nvme_pass_thru_guid,
				   ( ( void ** ) &nvme ) ) != 0 )
		return;
	buffer = aligned_buffer ( 4096, nvme->Mode->IoAlign );
	if ( ! buffer )
		return;
	if ( nvme_read_admin ( nvme, NVME_IDENTIFY, 0,
			       NVME_IDENTIFY_CONTROLLER, buffer ) == 0 ) {
		field_text ( report, "model", ( char * ) ( buffer + 24 ), 40 );
		field_text ( report, "serial", ( char * ) ( buffer + 4 ), 20 );
		field_text ( report, "firmware", ( char * ) ( buffer + 64 ), 8 );
		field_text ( report, "media", "ssd", VALUE_MAX );
	}
	memset ( buffer, 0, 4096 );
	/* 512 bytes: the number of dwords minus one goes in bits 16 and up */
	if ( nvme_read_admin ( nvme, NVME_GET_LOG_PAGE, NVME_ALL_NAMESPACES,
			       ( ( 127UL << 16 ) | NVME_LOG_HEALTH ),
			       buffer ) == 0 ) {
		field_text ( report, "health",
			     ( buffer[0] ? "failing" : "ok" ), VALUE_MAX );
		field_number ( report, "warning", buffer[0] );
		kelvin = ( buffer[1] | ( buffer[2] << 8 ) );
		if ( kelvin > 273 )
			field_number ( report, "temp_c", ( kelvin - 273 ) );
		field_number ( report, "spare_pct", buffer[3] );
		field_number ( report, "used_pct", buffer[5] );
		field_le ( report, "hours", buffer, 128, 16 );
		field_le ( report, "media_errors", buffer, 160, 16 );
		field_le ( report, "unsafe_shutdowns", buffer, 144, 16 );
	} else {
		field_text ( report, "health", "unknown", VALUE_MAX );
	}
	free_phys ( buffer, 4096 );
}

/**
 * Describe a SCSI or USB disk from its inquiry data
 *
 * @v report		Report
 * @v disk		Disk
 */
static void report_inquiry ( struct report *report, struct disk *disk ) {
	EFI_DISK_INFO_PROTOCOL *info;
	uint8_t inquiry[96];
	char model[26];
	UINT32 len = sizeof ( inquiry );

	if ( ( efi_open ( disk->handle, &disk_info_guid, &info ) != 0 ) ||
	     ( ( memcmp ( &info->Interface, &disk_info_scsi_guid,
			  sizeof ( EFI_GUID ) ) != 0 ) &&
	       ( memcmp ( &info->Interface, &disk_info_usb_guid,
			  sizeof ( EFI_GUID ) ) != 0 ) ) ||
	     ( info->Inquiry ( info, inquiry, &len ) != 0 ) ||
	     ( len < 36 ) )
		return;
	/* Vendor in bytes 8-15, product in 16-31 */
	memcpy ( model, ( inquiry + 8 ), 8 );
	model[8] = ' ';
	memcpy ( ( model + 9 ), ( inquiry + 16 ), 16 );
	model[25] = '\0';
	field_text ( report, "model", model, sizeof ( model ) );
	field_text ( report, "firmware", ( char * ) ( inquiry + 32 ), 4 );
}

/**
 * Say what the start of a disk holds: gpt, mbr, empty or data
 *
 * @v report		Report
 * @v disk		Disk
 */
static void report_content ( struct report *report, struct disk *disk ) {
	EFI_BLOCK_IO_MEDIA *media = disk->block->Media;
	size_t block = media->BlockSize;
	size_t len;
	uint8_t *data;
	const char *content = "data";
	size_t i;

	if ( ( block < 512 ) || ( block > CONTENT_BYTES ) ||
	     ( block & ( block - 1 ) ) )
		return;
	len = ( CONTENT_BYTES / block * block );
	if ( ( media->LastBlock + 1 ) < ( len / block ) )
		len = ( ( media->LastBlock + 1 ) * block );
	data = aligned_buffer ( len, media->IoAlign );
	if ( ! data )
		return;
	if ( disk->block->ReadBlocks ( disk->block, media->MediaId, 0, len,
				       data ) != 0 ) {
		free_phys ( data, len );
		return;
	}
	if ( ( len >= ( 2 * block ) ) &&
	     ( memcmp ( ( data + block ), "EFI PART", 8 ) == 0 ) ) {
		content = "gpt";
	} else if ( ( data[510] == 0x55 ) && ( data[511] == 0xaa ) ) {
		content = "mbr";
	} else {
		for ( i = 0 ; ( i < len ) && ( data[i] == 0 ) ; i++ ) {}
		if ( i == len )
			content = "empty";
	}
	field_text ( report, "content", content, VALUE_MAX );
	free_phys ( data, len );
}

/**
 * Describe one whole disk
 *
 * @v report		Report
 * @v disk		Disk
 * @v deadline		Time after which disks are no longer probed
 */
static void report_disk ( struct report *report, struct disk *disk,
			  unsigned long deadline ) {
	EFI_BLOCK_IO_MEDIA *media = disk->block->Media;
	const char *bus = disk_bus ( disk );

	record_start ( report, "disk" );
	field_text ( report, "bus", bus, VALUE_MAX );
	field_number ( report, "bytes",
		       ( ( media->LastBlock + 1 ) * media->BlockSize ) );
	field_number ( report, "block", media->BlockSize );
	field_number ( report, "removable", ( media->RemovableMedia ? 1 : 0 ) );
	if ( strcmp ( bus, "usb" ) == 0 ) {
		/* USB sticks can hang for seconds, and installs never go to them */
		report_inquiry ( report, disk );
	} else if ( currticks() > deadline ) {
		field_text ( report, "probe", "skipped", VALUE_MAX );
	} else {
		if ( strcmp ( bus, "nvme" ) == 0 )
			report_nvme ( report, disk );
		else if ( ( strcmp ( bus, "sata" ) == 0 ) ||
			  ( strcmp ( bus, "ide" ) == 0 ) )
			report_ata ( report, disk );
		else
			report_inquiry ( report, disk );
		report_content ( report, disk );
	}
	record_end ( report );
}

/**
 * Describe every whole disk with media
 *
 * @v report		Report
 * @v deadline		Time after which disks are no longer probed
 */
static void report_disks ( struct report *report, unsigned long deadline ) {
	EFI_BOOT_SERVICES *bs = efi_systab->BootServices;
	EFI_HANDLE *handles;
	struct disk disk;
	EFI_BLOCK_IO_MEDIA *media;
	UINTN count;
	UINTN i;
	unsigned int listed = 0;

	if ( bs->LocateHandleBuffer ( ByProtocol, &efi_block_io_protocol_guid,
				      NULL, &count, &handles ) != 0 )
		return;
	for ( i = 0 ; ( i < count ) && ( listed < ITEMS_MAX ) ; i++ ) {
		memset ( &disk, 0, sizeof ( disk ) );
		disk.handle = handles[i];
		if ( ( efi_open ( disk.handle, &efi_block_io_protocol_guid,
				  &disk.block ) != 0 ) ||
		     ( efi_open ( disk.handle, &efi_device_path_protocol_guid,
				  &disk.path ) != 0 ) )
			continue;
		media = disk.block->Media;
		/* Partitions, empty card readers and optical drives */
		if ( media->LogicalPartition || ( ! media->MediaPresent ) ||
		     ( media->RemovableMedia && media->ReadOnly ) )
			continue;
		disk.node = messaging_node ( disk.path );
		report_disk ( report, &disk, deadline );
		listed++;
	}
	bs->FreePool ( handles );
}

/* Network adapters */

/**
 * Add the PCI vendor and device of a network adapter
 *
 * @v report		Report
 * @v handle		Handle with Simple Network
 */
static void field_pci_id ( struct report *report, EFI_HANDLE handle ) {
	EFI_BOOT_SERVICES *bs = efi_systab->BootServices;
	EFI_DEVICE_PATH_PROTOCOL *path;
	EFI_PCI_IO_PROTOCOL *pci;
	EFI_HANDLE device;
	UINT32 id;

	if ( ( efi_open ( handle, &efi_device_path_protocol_guid,
			  &path ) != 0 ) ||
	     ( bs->LocateDevicePath ( &efi_pci_io_protocol_guid, &path,
				      &device ) != 0 ) ||
	     ( efi_open ( device, &efi_pci_io_protocol_guid, &pci ) != 0 ) ||
	     ( pci->Pci.Read ( pci, EfiPciIoWidthUint32, 0, 1, &id ) != 0 ) )
		return;
	record_add ( report, "\tpci=%04x:%04x", ( id & 0xffff ), ( id >> 16 ) );
}

/**
 * Describe every network adapter, once per hardware address
 *
 * @v report		Report
 */
static void report_network ( struct report *report ) {
	EFI_BOOT_SERVICES *bs = efi_systab->BootServices;
	struct net_device *booted = last_opened_netdev();
	EFI_SIMPLE_NETWORK_PROTOCOL *snp;
	EFI_SIMPLE_NETWORK_MODE *mode;
	EFI_HANDLE *handles;
	uint8_t seen[ITEMS_MAX][6];
	const uint8_t *mac;
	unsigned int listed = 0;
	unsigned int j;
	UINTN count;
	UINTN i;

	if ( bs->LocateHandleBuffer ( ByProtocol,
				      &efi_simple_network_protocol_guid,
				      NULL, &count, &handles ) != 0 )
		return;
	for ( i = 0 ; ( i < count ) && ( listed < ITEMS_MAX ) ; i++ ) {
		if ( efi_open ( handles[i], &efi_simple_network_protocol_guid,
				&snp ) != 0 )
			continue;
		mode = snp->Mode;
		if ( ( ! mode ) || ( mode->HwAddressSize != 6 ) )
			continue;
		mac = mode->PermanentAddress.Addr;
		if ( ! ( mac[0] | mac[1] | mac[2] | mac[3] | mac[4] | mac[5] ) )
			mac = mode->CurrentAddress.Addr;
		for ( j = 0 ; ( j < listed ) &&
			      memcmp ( seen[j], mac, 6 ) ; j++ ) {}
		if ( j < listed )
			continue;
		memcpy ( seen[listed++], mac, 6 );
		record_start ( report, "nic" );
		record_add ( report, "\tmac=%02x:%02x:%02x:%02x:%02x:%02x",
			     mac[0], mac[1], mac[2], mac[3], mac[4], mac[5] );
		field_pci_id ( report, handles[i] );
		field_text ( report, "link", ( ! mode->MediaPresentSupported ?
					       "unknown" : mode->MediaPresent ?
					       "up" : "down" ), VALUE_MAX );
		if ( booted && ( booted->ll_protocol->ll_addr_len == 6 ) &&
		     ( memcmp ( booted->ll_addr, mac, 6 ) == 0 ) )
			field_number ( report, "boot", 1 );
		record_end ( report );
	}
	bs->FreePool ( handles );
}

/* The command */

/**
 * Write the whole report
 *
 * @v report		Report to fill in
 */
static void write_report ( struct report *report ) {
	unsigned long started = currticks();
	unsigned long deadline =
		( started + ( PROBE_BUDGET_MS * TICKS_PER_SEC / 1000 ) );

	report->len = 0;
	report->truncated = 0;
	record_start ( report, "boot-anything-hardware 1" );
	record_end ( report );
	report_system ( report );
	report_processors ( report );
	report_memory ( report );
	report_disks ( report, deadline );
	report_network ( report );
	record_start ( report, "probe" );
	field_number ( report, "ms", ( ( currticks() - started ) * 1000 /
				       TICKS_PER_SEC ) );
	record_end ( report );
	/* record_end() always leaves room for this */
	report->len += snprintf ( report->text + report->len,
				  sizeof ( report->text ) - report->len,
				  "end%s\n",
				  ( report->truncated ? "\ttruncated=1" : "" ) );
}

/**
 * Post the report as the form field "report"
 *
 * @v report		Report
 * @v uri		URI
 * @v timeout		Timeout in ticks
 * @ret rc		Return status code
 */
static int post_report ( struct report *report, const char *uri,
			 unsigned long timeout ) {
	struct parameters *params;
	struct image *image;
	char *target;
	int rc;

	params = create_parameters ( PARAMS_NAME, NULL );
	if ( ! params )
		return -ENOMEM;
	if ( ! add_parameter ( params, "report", report->text,
			       PARAMETER_FORM ) ) {
		rc = -ENOMEM;
		goto out;
	}
	if ( asprintf ( &target, "%s##params=%s", uri, PARAMS_NAME ) < 0 ) {
		rc = -ENOMEM;
		goto out;
	}
	if ( ( rc = imgdownload_string ( target, timeout, 1, &image ) ) == 0 )
		unregister_image ( image );
	free ( target );
 out:
	/* The URI takes the list over; drop it if the URI never did */
	if ( ( params = find_parameters ( PARAMS_NAME ) ) ) {
		claim_parameters ( params );
		params_put ( params );
	}
	return rc;
}

/** "hardware" options */
struct hardware_options {
	/** Timeout for posting */
	unsigned long timeout;
};

/** "hardware" option list */
static struct option_descriptor hardware_opts[] = {
	OPTION_DESC ( "timeout", 't', required_argument,
		      struct hardware_options, timeout, parse_timeout ),
};

/** "hardware" command descriptor */
static struct command_descriptor hardware_cmd =
	COMMAND_DESC ( struct hardware_options, hardware_opts, 1, 1, "<uri>" );

/**
 * The "hardware" command
 *
 * @v argc		Argument count
 * @v argv		Argument list
 * @ret rc		Return status code
 */
static int hardware_exec ( int argc, char **argv ) {
	struct hardware_options opts;
	struct report *report;
	int rc;

	if ( ( rc = parse_options ( argc, argv, &hardware_cmd, &opts ) ) != 0 )
		return rc;
	if ( ! opts.timeout )
		opts.timeout = ( POST_TIMEOUT_MS * TICKS_PER_SEC / 1000 );
	report = zalloc ( sizeof ( *report ) );
	if ( ! report )
		return -ENOMEM;
	write_report ( report );
	rc = post_report ( report, argv[optind], opts.timeout );
	free ( report );
	return rc;
}

COMMAND ( hardware, hardware_exec );
