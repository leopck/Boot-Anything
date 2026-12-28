/* The picture, through the Graphics Output Protocol.
 *
 * The app draws into its own pixels. platform_present() scales them into a back buffer and copies
 * that to the screen in one Blt call, so nothing half drawn is ever shown. Blt takes pixels as
 * 0x00RRGGBB whatever the screen's own pixel format is, so every format works, including screens
 * that have no frame buffer at all. */

#include "efi_platform.h"

static const EFI_GUID GOP_GUID = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;

static struct {
	EFI_GRAPHICS_OUTPUT_PROTOCOL *gop;
	/* A copy, so that the app may keep its own struct wherever it likes. */
	struct platform_screen app;
	uint32_t *back;
	unsigned int scale;
	unsigned int x;
	unsigned int y;
} screen;

static EFI_GRAPHICS_OUTPUT_PROTOCOL *find_gop(void)
{
	void *gop;
	if (efi_boot->handle_protocol(efi_system->console_out_handle, &GOP_GUID, &gop) == EFI_SUCCESS)
		return gop;
	if (efi_boot->locate_protocol(&GOP_GUID, NULL, &gop) == EFI_SUCCESS)
		return gop;
	return NULL;
}

static unsigned int scale_for(const EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info, unsigned int width,
			      unsigned int height)
{
	unsigned int across = info->horizontal_resolution / width;
	unsigned int down = info->vertical_resolution / height;
	return across < down ? across : down;
}

/* The mode stays as it is if the picture fits: changing it is slow on some computers, and the
 * firmware may list modes that the monitor cannot show. Otherwise, the mode with the largest
 * scale, and of those the smallest. */
static bool choose_mode(EFI_GRAPHICS_OUTPUT_PROTOCOL *gop, unsigned int width, unsigned int height)
{
	if (scale_for(gop->mode->info, width, height) >= 1)
		return true;
	uint32_t best = gop->mode->max_mode;
	unsigned int best_scale = 0;
	uint64_t best_area = 0;
	for (uint32_t mode = 0; mode < gop->mode->max_mode; mode++) {
		EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info;
		uint64_t size;
		if (gop->query_mode(gop, mode, &size, &info) != EFI_SUCCESS)
			continue;
		unsigned int scale = scale_for(info, width, height);
		uint64_t area = (uint64_t)info->horizontal_resolution * info->vertical_resolution;
		if (scale > best_scale || (scale == best_scale && scale > 0 && area < best_area)) {
			best = mode;
			best_scale = scale;
			best_area = area;
		}
		efi_boot->free_pool(info);
	}
	return best_scale > 0 && gop->set_mode(gop, best) == EFI_SUCCESS;
}

bool platform_open_screen(struct platform_screen *app, unsigned int width, unsigned int height)
{
	EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = find_gop();
	if (!gop || width == 0 || height == 0 || !choose_mode(gop, width, height))
		return false;
	const EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = gop->mode->info;
	screen.gop = gop;
	screen.scale = scale_for(info, width, height);
	screen.x = (info->horizontal_resolution - width * screen.scale) / 2;
	screen.y = (info->vertical_resolution - height * screen.scale) / 2;
	screen.back = screen.scale > 1 ? platform_allocate((size_t)width * height * screen.scale * screen.scale * 4) : NULL;
	app->pixels = platform_allocate((size_t)width * height * 4);
	app->width = width;
	app->height = height;
	screen.app = *app;
	efi_system->con_out->enable_cursor(efi_system->con_out, false);
	uint32_t black = 0;
	gop->blt(gop, &black, EFI_BLT_VIDEO_FILL, 0, 0, 0, 0, info->horizontal_resolution, info->vertical_resolution, 0);
	return true;
}

bool efi_screen_is_open(void)
{
	return screen.gop != NULL;
}

static void scale_into_back_buffer(void)
{
	const struct platform_screen *app = &screen.app;
	unsigned int scale = screen.scale;
	size_t row_pixels = (size_t)app->width * scale;
	uint32_t *out = screen.back;
	for (unsigned int y = 0; y < app->height; y++) {
		const uint32_t *in = app->pixels + (size_t)y * app->width;
		uint32_t *row = out;
		for (unsigned int x = 0; x < app->width; x++) {
			for (unsigned int i = 0; i < scale; i++)
				*out++ = in[x];
		}
		for (unsigned int i = 1; i < scale; i++, out += row_pixels)
			memcpy(out, row, row_pixels * 4);
	}
}

void platform_present(void)
{
	if (!screen.gop)
		return;
	uint32_t *pixels = screen.app.pixels;
	if (screen.scale > 1) {
		scale_into_back_buffer();
		pixels = screen.back;
	}
	unsigned int width = screen.app.width * screen.scale;
	unsigned int height = screen.app.height * screen.scale;
	screen.gop->blt(screen.gop, pixels, EFI_BLT_BUFFER_TO_VIDEO, 0, 0, screen.x, screen.y, width, height, 0);
}
