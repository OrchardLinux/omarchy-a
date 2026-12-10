// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * xr-hapticsd: a force-feedback input device for the iPhone XR's Taptic Engine.
 *
 * The Taptic Engine is an audio actuator: it vibrates with whatever its
 * amplifier plays. With OrchardLinux/linux#380 it has a dedicated channel on the
 * speaker card, which the UCM profile exposes as its own PipeWire sink,
 * "Haptics". This daemon creates a uinput device with EV_FF (FF_RUMBLE,
 * FF_PERIODIC, FF_CONSTANT, FF_GAIN), so feedbackd, fftest and anything else
 * that drives a Linux vibrator works, and renders the effects that clients
 * play as a sine at the actuator's resonance into that sink.
 *
 * Effects are rendered as ff-memless does for rumble motors: the effect's
 * magnitude (rumble: strong, or weak / 2; periodic and constant: magnitude
 * with the envelope) sets the amplitude of the carrier.
 *
 * The stream starts with the first effect and stays open while effects keep
 * coming, so taps after the first start at once; it closes after an idle
 * time and PipeWire then suspends the sink and powers the amplifier down.
 */
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <math.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <sys/ioctl.h>

#include <pipewire/pipewire.h>
#include <spa/param/audio/format-utils.h>
#include <spa/param/props.h>
#include <spa/pod/builder.h>
#include <spa/utils/result.h>

#define RATE		48000
#define MAX_EFFECTS	16
#define QUANTUM		256	/* frames per cycle when the graph doesn't say */

static struct {
	const char *name;
	const char *target;	/* node.name of the haptics sink */
	double freq;		/* carrier, Hz */
	double max_db;		/* level of a full-scale effect, dBFS */
	double idle_s;		/* close the stream after this long without effects */
	int verbose;
} cfg = {
	.name = "xr-taptic-engine",
	.target = "alsa_output.platform-sound.HiFi__Haptics__sink",
	.freq = 165,
	.max_db = -10,
	.idle_s = 5,
};

struct effect {
	bool used;
	struct ff_effect e;
	/* playback */
	int repeat;		/* plays left, including the current one */
	uint64_t start;		/* sample at which the current play starts (after delay) */
};

static struct {
	struct pw_main_loop *loop;
	struct pw_context *context;
	struct pw_core *core;
	struct pw_stream *stream;
	struct spa_hook stream_listener;
	struct pw_registry *registry;
	struct spa_hook registry_listener;
	struct spa_source *uinput_src;
	struct spa_source *timer;
	int ufd;
	struct effect fx[MAX_EFFECTS];
	double gain;		/* FF_GAIN, 0..1 */
	uint64_t now;		/* samples rendered */
	uint64_t last_active;	/* last sample with an effect playing */
	double phase;
	int channels;
} st = { .gain = 1.0 };

#define dbg(...) do { if (cfg.verbose) fprintf(stderr, __VA_ARGS__); } while (0)

static void dbg_once_n(uint32_t n, uint64_t req)
{
	static uint32_t last;

	if (cfg.verbose > 1 && n != last)
		fprintf(stderr, "process: %u frames (requested %llu)\n", n, (unsigned long long)req);
	last = n;
}

/* ---- effects ---------------------------------------------------------- */

static uint64_t ms(unsigned v)
{
	return (uint64_t)v * RATE / 1000;
}

static double envelope(const struct ff_envelope *env, double level, uint64_t t, uint64_t len)
{
	uint64_t al = ms(env->attack_length), fl = ms(env->fade_length);
	double a = level, l0, l1;

	if (al && t < al) {
		l0 = env->attack_level / 32767.0;
		return l0 + (a - l0) * t / al;
	}
	if (len && fl && t + fl > len) {
		l1 = env->fade_level / 32767.0;
		return l1 + (a - l1) * (len - t) / fl;
	}
	return a;
}

/* Amplitude 0..1 of one effect at sample `t` after its start, or <0 when done. */
static double effect_level(const struct ff_effect *e, uint64_t t)
{
	uint64_t len = ms(e->replay.length);

	if (len && t >= len)
		return -1;
	switch (e->type) {
	case FF_RUMBLE: {
		double s = e->u.rumble.strong_magnitude / 65535.0;
		double w = e->u.rumble.weak_magnitude / 65535.0 / 2;
		return s > w ? s : w;
	}
	case FF_PERIODIC:
		return envelope(&e->u.periodic.envelope,
				fabs((double)e->u.periodic.magnitude) / 32767.0, t, len);
	case FF_CONSTANT:
		return envelope(&e->u.constant.envelope,
				fabs((double)e->u.constant.level) / 32767.0, t, len);
	}
	return -1;
}

static bool any_playing(void)
{
	for (int i = 0; i < MAX_EFFECTS; i++)
		if (st.fx[i].used && st.fx[i].repeat > 0)
			return true;
	return false;
}

/* Level of all effects at the current sample, advancing their plays. */
static double mix_level(void)
{
	double sum = 0;

	for (int i = 0; i < MAX_EFFECTS; i++) {
		struct effect *f = &st.fx[i];
		double l;

		if (!f->used || f->repeat <= 0 || st.now < f->start)
			continue;
		l = effect_level(&f->e, st.now - f->start);
		if (l < 0) {
			if (--f->repeat > 0)
				f->start = st.now + ms(f->e.replay.delay);
			continue;
		}
		sum += l;
	}
	sum *= st.gain;
	return sum > 1 ? 1 : sum;
}

/* ---- the haptics sink's volume ----------------------------------------- */

/*
 * The vibration strength is ours (and feedbackd's max-haptic-strength): keep
 * the haptics sink at full volume, unmuted, whatever a mixer or a new
 * device's default volume did to it.
 */
static void sink_full_volume(uint32_t id)
{
	uint8_t pod[256];
	struct spa_pod_builder b = SPA_POD_BUILDER_INIT(pod, sizeof(pod));
	float vol[1] = { 1.0f };
	struct pw_node *node;
	const struct spa_pod *param;

	node = pw_registry_bind(st.registry, id, PW_TYPE_INTERFACE_Node, PW_VERSION_NODE, 0);
	if (!node)
		return;
	param = spa_pod_builder_add_object(&b, SPA_TYPE_OBJECT_Props, SPA_PARAM_Props,
			SPA_PROP_channelVolumes, SPA_POD_Array(sizeof(float), SPA_TYPE_Float, 1, vol),
			SPA_PROP_mute, SPA_POD_Bool(false));
	pw_node_set_param(node, SPA_PARAM_Props, 0, param);
	pw_proxy_destroy((struct pw_proxy *)node);
	dbg("haptics sink %u: full volume\n", id);
}

static void on_global(void *data, uint32_t id, uint32_t permissions, const char *type,
		      uint32_t version, const struct spa_dict *props)
{
	const char *name;

	if (strcmp(type, PW_TYPE_INTERFACE_Node) || !props)
		return;
	name = spa_dict_lookup(props, PW_KEY_NODE_NAME);
	if (name && !strcmp(name, cfg.target))
		sink_full_volume(id);
}

static const struct pw_registry_events registry_events = {
	PW_VERSION_REGISTRY_EVENTS,
	.global = on_global,
};

/* ---- PipeWire stream -------------------------------------------------- */

static void on_process(void *data)
{
	struct pw_buffer *b = pw_stream_dequeue_buffer(st.stream);
	double amp = pow(10, cfg.max_db / 20), w = 2 * M_PI * cfg.freq / RATE;
	struct spa_buffer *buf;
	uint32_t n, stride;
	float *out;

	if (!b)
		return;
	buf = b->buffer;
	out = buf->datas[0].data;
	if (!out)
		return;
	stride = sizeof(float) * st.channels;
	n = buf->datas[0].maxsize / stride;
	/*
	 * Render only what the graph asks for: a full buffer would run ahead of
	 * real time and delay every effect that starts while the stream runs.
	 */
	if (b->requested && b->requested < n)
		n = b->requested;
	else if (!b->requested && n > QUANTUM)
		n = QUANTUM;
	dbg_once_n(n, b->requested);

	for (uint32_t i = 0; i < n; i++) {
		double l = mix_level();
		float v;

		/* Ramp the carrier's amplitude per sample would need state; the
		 * effect levels change slowly, envelopes handle the edges. */
		if (l > 0) {
			st.last_active = st.now;
			v = (float)(amp * l * sin(st.phase));
			st.phase += w;
			if (st.phase > 2 * M_PI)
				st.phase -= 2 * M_PI;
		} else {
			/* End on a zero crossing: let the current half cycle finish. */
			if (st.phase != 0 && st.now - st.last_active < RATE / cfg.freq) {
				double prev = st.phase;
				st.phase += w;
				if ((prev < M_PI && st.phase >= M_PI) || st.phase >= 2 * M_PI)
					st.phase = 0;
				v = 0;
			} else {
				st.phase = 0;
				v = 0;
			}
		}
		for (int c = 0; c < st.channels; c++)
			out[i * st.channels + c] = c == 0 ? v : 0;
		st.now++;
	}
	buf->datas[0].chunk->offset = 0;
	buf->datas[0].chunk->stride = stride;
	buf->datas[0].chunk->size = n * stride;
	pw_stream_queue_buffer(st.stream, b);
}

static void on_state(void *data, enum pw_stream_state old, enum pw_stream_state state,
		     const char *error)
{
	dbg("stream: %s%s%s\n", pw_stream_state_as_string(state), error ? ": " : "",
	    error ? error : "");
}

static const struct pw_stream_events stream_events = {
	PW_VERSION_STREAM_EVENTS,
	.state_changed = on_state,
	.process = on_process,
};

static int stream_create(void)
{
	uint8_t pod[1024];
	struct spa_pod_builder bld = SPA_POD_BUILDER_INIT(pod, sizeof(pod));
	const struct spa_pod *params[1];
	struct spa_audio_info_raw info = {
		.format = SPA_AUDIO_FORMAT_F32,
		.rate = RATE,
	};
	struct pw_properties *props;

	props = pw_properties_new(PW_KEY_MEDIA_TYPE, "Audio",
				  PW_KEY_MEDIA_CATEGORY, "Playback",
				  PW_KEY_MEDIA_ROLE, "Notification",
				  PW_KEY_APP_NAME, "xr-hapticsd",
				  PW_KEY_NODE_NAME, "xr-hapticsd",
				  PW_KEY_NODE_DESCRIPTION, "Taptic Engine",
				  PW_KEY_NODE_LATENCY, "256/48000",
				  /* our level is the vibration strength: don't let
				   * stream-restore or the role change it */
				  "state.restore-props", "false",
				  NULL);
	info.channels = 1;
	info.position[0] = SPA_AUDIO_CHANNEL_MONO;
	pw_properties_set(props, PW_KEY_TARGET_OBJECT, cfg.target);
	/* only ever the haptics sink, never the speakers */
	pw_properties_set(props, "node.dont-fallback", "true");
	pw_properties_set(props, "node.dont-move", "true");
	st.channels = info.channels;

	st.stream = pw_stream_new(st.core, "Taptic Engine", props);
	if (!st.stream)
		return -errno;
	pw_stream_add_listener(st.stream, &st.stream_listener, &stream_events, NULL);
	params[0] = spa_format_audio_raw_build(&bld, SPA_PARAM_EnumFormat, &info);
	return pw_stream_connect(st.stream, PW_DIRECTION_OUTPUT, PW_ID_ANY,
				 PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_MAP_BUFFERS,
				 params, 1);
}

static void stream_start(void)
{
	if (!st.stream && stream_create() < 0) {
		fprintf(stderr, "xr-hapticsd: can't create the stream\n");
		return;
	}
	pw_stream_set_active(st.stream, true);
	st.last_active = st.now;
}

static void stream_stop(void)
{
	if (!st.stream)
		return;
	pw_stream_destroy(st.stream);
	st.stream = NULL;
	dbg("stream closed\n");
}

static void on_timer(void *data, uint64_t expirations)
{
	if (st.stream && !any_playing() &&
	    st.now - st.last_active > (uint64_t)(cfg.idle_s * RATE))
		stream_stop();
}

/* ---- uinput ------------------------------------------------------------ */

static void ff_upload(int id)
{
	struct uinput_ff_upload up = { .request_id = id };

	if (ioctl(st.ufd, UI_BEGIN_FF_UPLOAD, &up) < 0) {
		perror("UI_BEGIN_FF_UPLOAD");
		return;
	}
	up.retval = 0;
	if (up.effect.id < 0 || up.effect.id >= MAX_EFFECTS)
		up.retval = -EINVAL;
	else if (up.effect.type != FF_RUMBLE && up.effect.type != FF_PERIODIC &&
		 up.effect.type != FF_CONSTANT)
		up.retval = -EINVAL;
	else {
		struct effect *f = &st.fx[up.effect.id];
		bool playing = f->used && f->repeat > 0;

		f->used = true;
		f->e = up.effect;
		if (!playing)
			f->repeat = 0;
		dbg("upload %d type %#x len %u\n", up.effect.id, up.effect.type,
		    up.effect.replay.length);
	}
	if (ioctl(st.ufd, UI_END_FF_UPLOAD, &up) < 0)
		perror("UI_END_FF_UPLOAD");
}

static void ff_erase(int id)
{
	struct uinput_ff_erase er = { .request_id = id };

	if (ioctl(st.ufd, UI_BEGIN_FF_ERASE, &er) < 0) {
		perror("UI_BEGIN_FF_ERASE");
		return;
	}
	er.retval = 0;
	if (er.effect_id < MAX_EFFECTS)
		st.fx[er.effect_id].used = false;
	if (ioctl(st.ufd, UI_END_FF_ERASE, &er) < 0)
		perror("UI_END_FF_ERASE");
}

static void ff_play(int id, int value)
{
	struct effect *f;

	if (id < 0 || id >= MAX_EFFECTS || !st.fx[id].used)
		return;
	f = &st.fx[id];
	dbg("play %d x%d\n", id, value);
	if (value <= 0) {
		/*
		 * Clients (feedbackd) stop an effect when its length has passed
		 * on their clock, which can be before our stream has rendered
		 * it all, or at all (while the stream connects): let a play of
		 * finite length finish, stop endless ones now.
		 */
		if (f->repeat > 0 && f->e.replay.length)
			f->repeat = 1;
		else
			f->repeat = 0;
		return;
	}
	f->repeat = value;
	stream_start();
	/* The stream may already be running: start from the next sample. */
	f->start = st.now + ms(f->e.replay.delay);
}

static void on_uinput(void *data, int fd, uint32_t mask)
{
	struct input_event ev;

	while (read(fd, &ev, sizeof(ev)) == sizeof(ev)) {
		if (ev.type == EV_UINPUT) {
			if (ev.code == UI_FF_UPLOAD)
				ff_upload(ev.value);
			else if (ev.code == UI_FF_ERASE)
				ff_erase(ev.value);
		} else if (ev.type == EV_FF) {
			if (ev.code == FF_GAIN)
				st.gain = ev.value / 65535.0;
			else
				ff_play(ev.code, ev.value);
		}
	}
}

static int uinput_create(void)
{
	struct uinput_setup us = {
		.id = { .bustype = BUS_VIRTUAL, .vendor = 0x05ac, .product = 0x0841, .version = 1 },
		.ff_effects_max = MAX_EFFECTS,
	};
	static const int ff[] = { FF_RUMBLE, FF_PERIODIC, FF_CONSTANT, FF_GAIN,
				  FF_SINE, FF_SQUARE, FF_TRIANGLE, FF_SAW_UP, FF_SAW_DOWN };
	int fd = open("/dev/uinput", O_RDWR | O_NONBLOCK | O_CLOEXEC);

	if (fd < 0) {
		perror("xr-hapticsd: /dev/uinput");
		return -1;
	}
	if (ioctl(fd, UI_SET_EVBIT, EV_FF) < 0)
		goto err;
	for (size_t i = 0; i < sizeof(ff) / sizeof(ff[0]); i++)
		if (ioctl(fd, UI_SET_FFBIT, ff[i]) < 0)
			goto err;
	snprintf(us.name, sizeof(us.name), "%s", cfg.name);
	if (ioctl(fd, UI_DEV_SETUP, &us) < 0 || ioctl(fd, UI_DEV_CREATE) < 0)
		goto err;
	return fd;
err:
	perror("xr-hapticsd: uinput setup");
	close(fd);
	return -1;
}

/* ---- main -------------------------------------------------------------- */

static void on_signal(void *data, int sig)
{
	pw_main_loop_quit(st.loop);
}

static void usage(void)
{
	printf("usage: xr-hapticsd [options]\n"
	       "  -t, --target NODE   haptics sink's node.name (default %s)\n"
	       "  -f, --freq HZ       carrier frequency (default %.0f)\n"
	       "  -l, --level DBFS    level of a full-scale effect (default %.0f, max -3)\n"
	       "  -i, --idle S        close the stream after S idle seconds (default %.0f)\n"
	       "  -n, --name NAME     input device name (default %s)\n"
	       "  -v, --verbose\n",
	       cfg.target, cfg.freq, cfg.max_db, cfg.idle_s, cfg.name);
}

int main(int argc, char **argv)
{
	static const struct option opts[] = {
		{ "target", required_argument, NULL, 't' },
		{ "freq", required_argument, NULL, 'f' },
		{ "level", required_argument, NULL, 'l' },
		{ "idle", required_argument, NULL, 'i' },
		{ "name", required_argument, NULL, 'n' },
		{ "verbose", no_argument, NULL, 'v' },
		{ "help", no_argument, NULL, 'h' },
		{ 0 }
	};
	struct timespec ival = { .tv_sec = 1 };
	int c;

	while ((c = getopt_long(argc, argv, "t:f:l:i:n:vh", opts, NULL)) != -1) {
		switch (c) {
		case 't': cfg.target = optarg; break;
		case 'f': cfg.freq = atof(optarg); break;
		case 'l': cfg.max_db = atof(optarg); break;
		case 'i': cfg.idle_s = atof(optarg); break;
		case 'n': cfg.name = optarg; break;
		case 'v': cfg.verbose++; break;
		case 'h': usage(); return 0;
		default: usage(); return 2;
		}
	}
	if (cfg.max_db > -3)
		cfg.max_db = -3;
	if (cfg.freq < 40 || cfg.freq > 500) {
		fprintf(stderr, "xr-hapticsd: frequency out of range\n");
		return 2;
	}

	pw_init(&argc, &argv);
	st.loop = pw_main_loop_new(NULL);
	st.context = pw_context_new(pw_main_loop_get_loop(st.loop), NULL, 0);
	st.core = pw_context_connect(st.context, NULL, 0);
	if (!st.core) {
		perror("xr-hapticsd: can't connect to PipeWire");
		return 1;
	}
	st.registry = pw_core_get_registry(st.core, PW_VERSION_REGISTRY, 0);
	pw_registry_add_listener(st.registry, &st.registry_listener, &registry_events, NULL);
	st.ufd = uinput_create();
	if (st.ufd < 0)
		return 1;

	struct pw_loop *l = pw_main_loop_get_loop(st.loop);
	st.uinput_src = pw_loop_add_io(l, st.ufd, SPA_IO_IN, false, on_uinput, NULL);
	st.timer = pw_loop_add_timer(l, on_timer, NULL);
	pw_loop_update_timer(l, st.timer, &ival, &ival, false);
	pw_loop_add_signal(l, SIGINT, on_signal, NULL);
	pw_loop_add_signal(l, SIGTERM, on_signal, NULL);

	fprintf(stderr, "xr-hapticsd: %s, %.0f Hz, %.0f dBFS, %s\n", cfg.name, cfg.freq,
		cfg.max_db, cfg.target);
	pw_main_loop_run(st.loop);

	stream_stop();
	pw_proxy_destroy((struct pw_proxy *)st.registry);
	ioctl(st.ufd, UI_DEV_DESTROY);
	close(st.ufd);
	pw_core_disconnect(st.core);
	pw_context_destroy(st.context);
	pw_main_loop_destroy(st.loop);
	pw_deinit();
	return 0;
}
