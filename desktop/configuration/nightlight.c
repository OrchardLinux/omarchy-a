/*
 * omarchy-nightlight: hold a warm white point on every output.
 *
 * Usage: omarchy-nightlight KELVIN | --check
 *
 * Loads a gamma table for the colour temperature through wlr-gamma-control
 * and keeps it until it is stopped: the compositor drops the table when its
 * client goes, so stopping this helper is how the night light goes off. The
 * display driver applies the table (a CRTC's GAMMA_LUT), so nothing is drawn,
 * no frame is blended and a screenshot keeps its colours.
 *
 * --check loads nothing and only answers whether an output takes a table.
 *
 * It runs until it is killed, and goes with the process that started it (the
 * shell): left behind, it would keep the table and the next one could not
 * take it. Exit status otherwise: 0 --check: yes, 1 an
 * error, 2 no output takes a gamma table (a display driver without one, such
 * as simpledrm, or another client holds it).
 */
#define _GNU_SOURCE

#include <errno.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define KELVIN_MIN 1000
#define KELVIN_MAX 10000
#define KELVIN_DAY 6500

/* Tanner Helland's fit of the black body's colour, 0..255 for each channel. */
static void black_body(int kelvin, double rgb[3])
{
	double t = kelvin / 100.0;
	int c;

	rgb[0] = t <= 66 ? 255 : 329.698727446 * pow(t - 60, -0.1332047592);
	rgb[1] = t <= 66 ? 99.4708025861 * log(t) - 161.1195681661
			 : 288.1221695283 * pow(t - 60, -0.0755148492);
	rgb[2] = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * log(t - 10) - 305.0447927307;
	for (c = 0; c < 3; c++)
		rgb[c] = rgb[c] < 0 ? 0 : rgb[c] > 255 ? 255 : rgb[c];
}

/* The channels' gains for @kelvin, with daylight (6500 K) as no change. */
static void white_point(int kelvin, double gain[3])
{
	double day[3];
	int c;

	black_body(kelvin, gain);
	black_body(KELVIN_DAY, day);
	for (c = 0; c < 3; c++) {
		gain[c] /= day[c];
		if (gain[c] > 1)
			gain[c] = 1;
	}
}

/* @table holds three ramps of @size entries: red, green, blue. */
static void fill_ramps(uint16_t *table, uint32_t size, const double gain[3])
{
	uint32_t c, i;

	for (c = 0; c < 3; c++)
		for (i = 0; i < size; i++)
			table[c * size + i] =
				(uint16_t)(65535.0 * gain[c] * i / (size > 1 ? size - 1 : 1) + 0.5);
}

static bool parse_kelvin(const char *arg, int *kelvin)
{
	char *end;
	long v;

	if (!arg || !*arg)
		return false;
	errno = 0;
	v = strtol(arg, &end, 10);
	if (errno || *end || v < KELVIN_MIN || v > KELVIN_MAX)
		return false;
	*kelvin = (int)v;
	return true;
}

#ifndef NIGHTLIGHT_TEST

/* Linux only, so the ramps above also build and run in the tests on a Mac. */
#include <signal.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <unistd.h>
#include <wayland-client.h>
#include "wlr-gamma-control-unstable-v1-client-protocol.h"

struct output {
	struct output *next;
	uint32_t name;
	struct wl_output *wl;
	struct zwlr_gamma_control_v1 *control;
	bool answered, takes_table;
};

static struct zwlr_gamma_control_manager_v1 *g_manager;
static struct output *g_outputs;
static double g_gain[3];
static bool g_check;

static void control_gamma_size(void *data, struct zwlr_gamma_control_v1 *control, uint32_t size)
{
	struct output *out = data;
	size_t bytes = 3 * (size_t)size * sizeof(uint16_t);
	uint16_t *table;
	int fd;

	out->answered = true;
	out->takes_table = size > 0;
	if (g_check || !size)
		return;

	fd = memfd_create("omarchy-nightlight", MFD_CLOEXEC);
	if (fd < 0 || ftruncate(fd, (off_t)bytes) < 0) {
		perror("omarchy-nightlight: gamma table");
		exit(1);
	}
	table = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (table == MAP_FAILED) {
		perror("omarchy-nightlight: gamma table");
		exit(1);
	}
	fill_ramps(table, size, g_gain);
	munmap(table, bytes);
	zwlr_gamma_control_v1_set_gamma(control, fd);
	close(fd);
}

static void control_failed(void *data, struct zwlr_gamma_control_v1 *control)
{
	struct output *out = data;

	out->answered = true;
	out->takes_table = false;
	zwlr_gamma_control_v1_destroy(control);
	out->control = NULL;
}

static const struct zwlr_gamma_control_v1_listener control_listener = {
	.gamma_size = control_gamma_size,
	.failed = control_failed,
};

static void output_take(struct output *out)
{
	if (!g_manager || out->control || out->answered)
		return;
	out->control = zwlr_gamma_control_manager_v1_get_gamma_control(g_manager, out->wl);
	zwlr_gamma_control_v1_add_listener(out->control, &control_listener, out);
}

static void registry_global(void *data, struct wl_registry *registry, uint32_t name,
			    const char *interface, uint32_t version)
{
	struct output *out;

	(void)data;
	(void)version;
	if (!strcmp(interface, zwlr_gamma_control_manager_v1_interface.name)) {
		g_manager = wl_registry_bind(registry, name,
					     &zwlr_gamma_control_manager_v1_interface, 1);
		for (out = g_outputs; out; out = out->next)
			output_take(out);
	} else if (!strcmp(interface, wl_output_interface.name)) {
		out = calloc(1, sizeof(*out));
		if (!out)
			exit(1);
		out->name = name;
		out->wl = wl_registry_bind(registry, name, &wl_output_interface, 1);
		out->next = g_outputs;
		g_outputs = out;
		output_take(out);
	}
}

/* An output that goes takes its table with it; one that comes gets a new one. */
static void registry_global_remove(void *data, struct wl_registry *registry, uint32_t name)
{
	struct output **link, *out;

	(void)data;
	(void)registry;
	for (link = &g_outputs; (out = *link); link = &out->next) {
		if (out->name != name)
			continue;
		*link = out->next;
		if (out->control)
			zwlr_gamma_control_v1_destroy(out->control);
		wl_output_destroy(out->wl);
		free(out);
		return;
	}
}

static const struct wl_registry_listener registry_listener = {
	.global = registry_global,
	.global_remove = registry_global_remove,
};

int main(int argc, char **argv)
{
	pid_t parent = getppid();
	struct wl_display *display;
	struct output *out;
	bool any = false;
	int kelvin = 0;

	g_check = argc == 2 && !strcmp(argv[1], "--check");
	if (argc != 2 || (!g_check && !parse_kelvin(argv[1], &kelvin))) {
		fprintf(stderr, "usage: omarchy-nightlight KELVIN (%d-%d) | --check\n",
			KELVIN_MIN, KELVIN_MAX);
		return 1;
	}
	if (!g_check)
		white_point(kelvin, g_gain);
	if (prctl(PR_SET_PDEATHSIG, SIGTERM) < 0 || getppid() != parent)
		return 1;

	display = wl_display_connect(NULL);
	if (!display) {
		fprintf(stderr, "omarchy-nightlight: no Wayland display\n");
		return 1;
	}
	wl_registry_add_listener(wl_display_get_registry(display), &registry_listener, NULL);
	/* The globals, then every output's answer. */
	if (wl_display_roundtrip(display) < 0 || wl_display_roundtrip(display) < 0) {
		fprintf(stderr, "omarchy-nightlight: lost the Wayland display\n");
		return 1;
	}
	for (out = g_outputs; out; out = out->next)
		any = any || out->takes_table;
	if (!g_manager || !any) {
		fprintf(stderr, "omarchy-nightlight: no output takes a gamma table\n");
		return 2;
	}
	if (g_check)
		return 0;

	while (wl_display_dispatch(display) >= 0)
		;
	fprintf(stderr, "omarchy-nightlight: lost the Wayland display\n");
	return 1;
}

#endif
