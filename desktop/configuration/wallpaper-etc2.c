/*
 * omarchy-wallpaper-etc2: turn a picture into a compressed texture. Reads a
 * binary PPM (P6, 8 bits) and writes a KTX file with one ETC2 RGB8 image, half
 * a byte per pixel, which Qt hands to the GPU as it is.
 *
 * Usage: omarchy-wallpaper-etc2 < picture.ppm > picture.ktx
 *
 * The encoder is Mesa's (etc2/u_format_etc2_enc.c, unchanged).
 *
 * Build: cc -O2 -Wall -Wextra -Werror -std=c99 -Ietc2 wallpaper-etc2.c etc2/u_format_etc2_enc.c -o omarchy-wallpaper-etc2
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "u_format_etc2_enc.h"

#define MAX_SIDE 8192

/* The header's next number; comments run from # to the end of the line. */
static unsigned number(void)
{
	unsigned value = 0;
	int c = getchar();

	while (c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '#') {
		if (c == '#')
			while (c != '\n' && c != EOF)
				c = getchar();
		c = getchar();
	}
	for (; c >= '0' && c <= '9' && value <= MAX_SIDE; c = getchar())
		value = value * 10 + (unsigned)(c - '0');
	return value;
}

int main(void)
{
	if (getchar() != 'P' || getchar() != '6')
		return 1;
	unsigned width = number(), height = number(), max = number();
	if (!width || !height || width > MAX_SIDE || height > MAX_SIDE || max != 255)
		return 1;

	uint32_t stride = (width + 3) / 4 * 8;
	uint32_t size = stride * ((height + 3) / 4);
	uint8_t *rgba = malloc((size_t)width * 4 * 4);
	uint8_t *blocks = malloc(stride);
	if (!rgba || !blocks)
		return 1;

	/* KTX 1: GL_COMPRESSED_RGB8_ETC2, base format GL_RGB, one face, one level. */
	const uint32_t header[] = {0x04030201, 0, 1, 0, 0x9274, 0x1907, width, height,
				   0, 0, 1, 1, 0, size};
	fwrite("\xABKTX 11\xBB\r\n\x1A\n", 1, 12, stdout);
	fwrite(header, sizeof(header), 1, stdout);

	/* Four rows at a time: one row of blocks. */
	for (unsigned y = 0; y < height; y += 4) {
		unsigned rows = height - y < 4 ? height - y : 4;
		for (size_t i = 0; i < (size_t)rows * width; i++) {
			if (fread(rgba + i * 4, 1, 3, stdin) != 3)
				return 1;
			rgba[i * 4 + 3] = 255;
		}
		util_format_etc2_encode_rgba8(PIPE_FORMAT_ETC2_RGB8, blocks, stride,
					      rgba, width * 4, width, rows);
		fwrite(blocks, 1, stride, stdout);
	}
	return fflush(stdout) || ferror(stdout);
}
