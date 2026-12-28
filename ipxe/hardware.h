#ifndef _IPXE_HARDWARE_H
#define _IPXE_HARDWARE_H

/** @file
 *
 * Hardware report: the UEFI storage protocols that iPXE does not import
 *
 * Only the members that the hardware report uses are named; the layouts follow the UEFI
 * specification 2.10, sections 13.13 (ATA pass-through), 13.15 (NVMe pass-through) and the
 * Platform Initialization specification volume 5 (disk information).
 */

FILE_LICENCE ( GPL2_OR_LATER_OR_UBDL );

#include <ipxe/efi/efi.h>

/** EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL */
#define EFI_NVME_PASS_THRU_GUID						\
	{ 0x52c78312, 0x8edc, 0x4233,					\
	  { 0x98, 0xf2, 0x1a, 0x1a, 0xa5, 0xe3, 0x88, 0xa5 } }

/** EFI_ATA_PASS_THRU_PROTOCOL */
#define EFI_ATA_PASS_THRU_GUID						\
	{ 0x1d3de7f0, 0x0807, 0x424f,					\
	  { 0xaa, 0x69, 0x11, 0xa5, 0x4e, 0x19, 0xa4, 0x6f } }

/** EFI_DISK_INFO_PROTOCOL */
#define EFI_DISK_INFO_GUID						\
	{ 0xd432a67f, 0x14dc, 0x484b,					\
	  { 0xb3, 0xbb, 0x3f, 0x02, 0x91, 0x84, 0x93, 0x27 } }

/** Disk information interface: IDE */
#define EFI_DISK_INFO_IDE_GUID						\
	{ 0x5e948fe3, 0x26d3, 0x42b5,					\
	  { 0xaf, 0x17, 0x61, 0x02, 0x87, 0x18, 0x8d, 0xec } }

/** Disk information interface: AHCI */
#define EFI_DISK_INFO_AHCI_GUID						\
	{ 0x9e498932, 0x4abc, 0x45af,					\
	  { 0xa3, 0x4d, 0x02, 0x47, 0x78, 0x7b, 0xe7, 0xc6 } }

/** Disk information interface: SCSI */
#define EFI_DISK_INFO_SCSI_GUID						\
	{ 0x08f74baa, 0xea36, 0x41d9,					\
	  { 0x95, 0x21, 0x21, 0xa7, 0x0f, 0x87, 0x80, 0xbc } }

/** Disk information interface: USB */
#define EFI_DISK_INFO_USB_GUID						\
	{ 0xcb871572, 0xc11a, 0x47b5,					\
	  { 0xb4, 0x92, 0x67, 0x5e, 0xaf, 0xa7, 0x77, 0x27 } }

/** An NVMe command */
typedef struct {
	/** Opcode in bits 0-7, fused operation in bits 8-9 */
	UINT32 Cdw0;
	/** Which of the following command dwords are valid */
	UINT8 Flags;
	/** Namespace */
	UINT32 Nsid;
	UINT32 Cdw2;
	UINT32 Cdw3;
	UINT32 Cdw10;
	UINT32 Cdw11;
	UINT32 Cdw12;
	UINT32 Cdw13;
	UINT32 Cdw14;
	UINT32 Cdw15;
} EFI_NVM_EXPRESS_COMMAND;

/** Command dword 10 is valid */
#define NVME_CDW10_VALID 0x04

/** An NVMe completion */
typedef struct {
	UINT32 DW0;
	UINT32 DW1;
	UINT32 DW2;
	UINT32 DW3;
} EFI_NVM_EXPRESS_COMPLETION;

/** An NVMe command packet */
typedef struct {
	/** Timeout in 100 ns units; 0 waits forever */
	UINT64 CommandTimeout;
	VOID *TransferBuffer;
	UINT32 TransferLength;
	VOID *MetadataBuffer;
	UINT32 MetadataLength;
	/** NVME_ADMIN_QUEUE or the I/O queue */
	UINT8 QueueType;
	EFI_NVM_EXPRESS_COMMAND *NvmeCmd;
	EFI_NVM_EXPRESS_COMPLETION *NvmeCompletion;
} EFI_NVM_EXPRESS_PASS_THRU_COMMAND_PACKET;

/** The admin queue */
#define NVME_ADMIN_QUEUE 0x00

/** NVMe pass-through mode */
typedef struct {
	UINT32 Attributes;
	/** Required alignment of buffers */
	UINT32 IoAlign;
	UINT32 NvmeVersion;
} EFI_NVM_EXPRESS_PASS_THRU_MODE;

typedef struct _EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL
	EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL;

/** NVMe pass-through protocol */
struct _EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL {
	EFI_NVM_EXPRESS_PASS_THRU_MODE *Mode;
	EFI_STATUS ( EFIAPI *PassThru ) (
		EFI_NVM_EXPRESS_PASS_THRU_PROTOCOL *This, UINT32 NamespaceId,
		EFI_NVM_EXPRESS_PASS_THRU_COMMAND_PACKET *Packet,
		EFI_EVENT Event );
	VOID *GetNextNamespace;
	VOID *BuildDevicePath;
	VOID *GetNamespace;
};

/** An ATA command block */
typedef struct {
	UINT8 Reserved1[2];
	UINT8 AtaCommand;
	UINT8 AtaFeatures;
	UINT8 AtaSectorNumber;
	UINT8 AtaCylinderLow;
	UINT8 AtaCylinderHigh;
	UINT8 AtaDeviceHead;
	UINT8 AtaSectorNumberExp;
	UINT8 AtaCylinderLowExp;
	UINT8 AtaCylinderHighExp;
	UINT8 AtaFeaturesExp;
	UINT8 AtaSectorCount;
	UINT8 AtaSectorCountExp;
	UINT8 Reserved2[6];
} EFI_ATA_COMMAND_BLOCK;

/** An ATA status block */
typedef struct {
	UINT8 Reserved1[2];
	UINT8 AtaStatus;
	UINT8 AtaError;
	UINT8 AtaSectorNumber;
	UINT8 AtaCylinderLow;
	UINT8 AtaCylinderHigh;
	UINT8 AtaDeviceHead;
	UINT8 AtaSectorNumberExp;
	UINT8 AtaCylinderLowExp;
	UINT8 AtaCylinderHighExp;
	UINT8 Reserved2;
	UINT8 AtaSectorCount;
	UINT8 AtaSectorCountExp;
	UINT8 Reserved3[6];
} EFI_ATA_STATUS_BLOCK;

/** An ATA command packet */
typedef struct {
	EFI_ATA_STATUS_BLOCK *Asb;
	EFI_ATA_COMMAND_BLOCK *Acb;
	/** Timeout in 100 ns units; 0 waits forever */
	UINT64 Timeout;
	VOID *InDataBuffer;
	VOID *OutDataBuffer;
	UINT32 InTransferLength;
	UINT32 OutTransferLength;
	UINT8 Protocol;
	UINT8 Length;
} EFI_ATA_PASS_THRU_COMMAND_PACKET;

/** An ATA command that moves no data */
#define EFI_ATA_PASS_THRU_PROTOCOL_ATA_NON_DATA 0x02

/** An ATA command that reads data with PIO */
#define EFI_ATA_PASS_THRU_PROTOCOL_PIO_DATA_IN 0x04

/** Transfer lengths count bytes */
#define EFI_ATA_PASS_THRU_LENGTH_BYTES 0x80

/** No data transfer */
#define EFI_ATA_PASS_THRU_LENGTH_NO_DATA_TRANSFER 0x00

/** Transfer length is in the sector count register */
#define EFI_ATA_PASS_THRU_LENGTH_SECTOR_COUNT 0x20

/** ATA pass-through mode */
typedef struct {
	UINT32 Attributes;
	/** Required alignment of buffers */
	UINT32 IoAlign;
} EFI_ATA_PASS_THRU_MODE;

typedef struct _EFI_ATA_PASS_THRU_PROTOCOL EFI_ATA_PASS_THRU_PROTOCOL;

/** ATA pass-through protocol */
struct _EFI_ATA_PASS_THRU_PROTOCOL {
	EFI_ATA_PASS_THRU_MODE *Mode;
	EFI_STATUS ( EFIAPI *PassThru ) (
		EFI_ATA_PASS_THRU_PROTOCOL *This, UINT16 Port,
		UINT16 PortMultiplierPort,
		EFI_ATA_PASS_THRU_COMMAND_PACKET *Packet, EFI_EVENT Event );
	VOID *GetNextPort;
	VOID *GetNextDevice;
	VOID *BuildDevicePath;
	VOID *GetDevice;
	VOID *ResetPort;
	VOID *ResetDevice;
};

typedef struct _EFI_DISK_INFO_PROTOCOL EFI_DISK_INFO_PROTOCOL;

/** Disk information protocol */
struct _EFI_DISK_INFO_PROTOCOL {
	/** Which kind of disk this is: one of the EFI_DISK_INFO_*_GUID */
	EFI_GUID Interface;
	EFI_STATUS ( EFIAPI *Inquiry ) ( EFI_DISK_INFO_PROTOCOL *This,
					 VOID *InquiryData,
					 UINT32 *InquiryDataSize );
	EFI_STATUS ( EFIAPI *Identify ) ( EFI_DISK_INFO_PROTOCOL *This,
					  VOID *IdentifyData,
					  UINT32 *IdentifyDataSize );
	VOID *SenseData;
	VOID *WhichIde;
};

#endif /* _IPXE_HARDWARE_H */
