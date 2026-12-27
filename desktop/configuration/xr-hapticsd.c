// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * xr-hapticsd: a force-feedback input device for the A12 iPhones' Taptic Engine
 * (iPhone XR, XS and XS Max: every board whose speaker card carries it; the
 * iPhone 6s and 6s Plus carry theirs the same way with OrchardLinux/linux#520).
 *
 * The Taptic Engine is an audio actuator: it vibrates with whatever its
 * amplifier plays. With OrchardLinux/linux#380 it has a channel of its own on
 * the speaker card: where the card's TDM slots carry it, the kernel plays
 * four channels (a pad, the two speakers, the actuator) and advertises that
 * layout as the card component cfg-haptic-pcm:4; the iPhone 7 needs no pad and
 * has cfg-haptic-pcm:3. The UCM profile splits only the speakers off that PCM
 * as a sink, so the actuator is never offered as a sound output; this daemon
 * plays into the last channel of the card's internal node with all of them
 * instead, found by that component. It creates a uinput device with EV_FF
 * (FF_RUMBLE, FF_PERIODIC, FF_CONSTANT, FF_GAIN), so feedbackd, fftest and
 * anything else that drives a Linux vibrator works, and renders the effects
 * that clients play as a sine at the actuator's resonance into that sink.
 *
 * Effects are rendered as ff-memless does for rumble motors: the effect's
 * magnitude (rumble: strong, or weak / 2; periodic and constant: magnitude
 * with the envelope) sets the amplitude of the carrier.
 *
 * The stream starts with the first effect and stays open while effects keep
 * coming, so taps after the first start at once; it closes after an idle
 * time and PipeWire then suspends the sink and powers the amplifier down.
 *
 * The stream asks for short cycles, but sound that plays on the same PCM skips
 * whenever its cycle changes. So while the speakers play, the stream takes the
 * cycle they have, and one that had asked for short cycles before they started
 * stays open until they stop.
 *
 * Nothing runs at idle: the daemon sleeps in poll() on the uinput device and
 * the PipeWire socket. The idle timer is one-shot, armed when the last effect
 * ends and disarmed when the next one plays.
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
#include <spa/param/audio/raw-json.h>
#include <spa/param/audio/raw-types.h>
#include <spa/pod/builder.h>
#include <spa/utils/result.h>

#define RATE		48000
/* The kernel's haptics layout, its channel count follows; the last is the actuator */
#define HAPTIC_COMPONENT "cfg-haptic-pcm:"
#define MAX_EFFECTS	16
#define QUANTUM		256	/* frames per cycle when the graph doesn't say */
#define SHORT_CYCLES	"256/48000"

static struct {
	const char *name;
	const char *target;	/* node.name to play into, NULL: find it */
	double freq;		/* carrier, Hz */
	double max_db;		/* level of a full-scale effect, dBFS */
	double idle_s;		/* close the stream after this long without effects */
	double fade;		/* periods an effect's start and end take; 0: at once */
	int verbose;
	char board[128];	/* the compatible whose settings file was read */
} cfg = {
	.name = "xr-taptic-engine",
	.freq = 165,
	.max_db = -10,
	.idle_s = 5,
};

/* ---- per-board settings ------------------------------------------------ */

/*
 * Actuators differ, so a board may ship settings of its own: like feedbackd's
 * board themes, the file of the first device tree compatible that has one,
 * BOARD_CONF_DIR/<compatible>.conf. Lines are "key = value" with the keys
 * freq, level, idle and fade (the options' units); "#" starts a comment. Options
 * on the command line win over the file.
 */
#define BOARD_CONF_DIR	"/usr/share/xr-hapticsd"
#define DT_COMPATIBLE	"/proc/device-tree/compatible"

static bool board_conf_load(const char *path)
{
	FILE *f = fopen(path, "re");
	char line[256];
	int n = 0;

	if (!f)
		return false;
	while (fgets(line, sizeof(line), f)) {
		char key[16], *hash = strchr(line, '#');
		double v;

		n++;
		if (hash)
			*hash = '\0';
		if (line[strspn(line, " \t\r\n")] == '\0')
			continue;
		if (sscanf(line, " %15[a-z] = %lf", key, &v) != 2)
			fprintf(stderr, "xr-hapticsd: %s:%d: not \"key = value\"\n", path, n);
		else if (!strcmp(key, "freq"))
			cfg.freq = v;
		else if (!strcmp(key, "level"))
			cfg.max_db = v;
		else if (!strcmp(key, "idle"))
			cfg.idle_s = v;
		else if (!strcmp(key, "fade"))
			cfg.fade = v;
		else
			fprintf(stderr, "xr-hapticsd: %s:%d: unknown key %s\n", path, n, key);
	}
	fclose(f);
	return true;
}

static void board_conf(void)
{
	char buf[1024], path[sizeof(BOARD_CONF_DIR) + 160];
	int fd = open(DT_COMPATIBLE, O_RDONLY | O_CLOEXEC);
	ssize_t len;

	if (fd < 0)
		return;
	len = read(fd, buf, sizeof(buf) - 1);
	close(fd);
	if (len <= 0)
		return;
	buf[len] = '\0';
	for (char *c = buf; c < buf + len; c += strlen(c) + 1) {
		if (!*c || strchr(c, '/') || strlen(c) >= sizeof(cfg.board))
			continue;
		snprintf(path, sizeof(path), BOARD_CONF_DIR "/%s.conf", c);
		if (board_conf_load(path)) {
			snprintf(cfg.board, sizeof(cfg.board), "%s", c);
			return;
		}
	}
}

struct effect {
	bool used;
	bool erased;		/* erased while its play finishes: free it then */
	struct ff_effect e;
	/* playback */
	int repeat;		/* plays left, including the current one */
	uint64_t start;		/* sample at which the current play starts (after delay) */
	uint64_t end;		/* stopped: sample at which the play ends, 0 = its length */
	uint64_t played_ns;	/* CLOCK_MONOTONIC of the client's play */
};

static struct {
	struct pw_main_loop *loop;
	struct pw_context *context;
	struct pw_core *core;
	struct pw_stream *stream;
	struct spa_hook stream_listener;
	struct spa_hook core_listener;
	struct pw_registry *registry;
	struct spa_hook registry_listener;
	struct spa_source *uinput_src;
	struct spa_source *idle_timer;
	bool idle_armed;
	int ufd;
	struct effect fx[MAX_EFFECTS];
	double gain;		/* FF_GAIN, 0..1 */
	uint64_t now;		/* samples rendered */
	uint64_t last_active;	/* last sample with an effect playing */
	double phase;
	double tail_amp;	/* carrier amplitude when the last effect ended */
	int channels;
	/* the node that carries the actuator's channel */
	uint32_t node_id;
	char node_name[256];
	char node_path[64];	/* its PCM */
	bool short_cycles;	/* the stream asked for them */
	uint32_t position;	/* the actuator's channel position on it */
} st = { .gain = 1.0, .node_id = SPA_ID_INVALID };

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
		l = f->end && st.now >= f->end ? -1 : effect_level(&f->e, st.now - f->start);
		if (l < 0) {
			if (--f->repeat > 0)
				f->start = st.now + ms(f->e.replay.delay);
			else if (f->erased)
				f->used = f->erased = false;
			continue;
		}
		sum += l;
	}
	sum *= st.gain;
	return sum > 1 ? 1 : sum;
}

/*
 * A carrier that starts or stops at once gives the actuator a knock, which
 * sounds metallic. So the level passes through two moving averages, which turn
 * every step into an S-curve and end it exactly. Integers, so that nothing
 * remains of an effect.
 */
#define FADE_MAX	2400	/* samples of one average */

static struct {
	int64_t first[FADE_MAX], second[FADE_MAX], sum1, sum2;
	int pos;
} fade;

static double fade_level(double level)
{
	int len = fmin(cfg.fade * RATE / cfg.freq / 2, FADE_MAX);
	int64_t in = llrint(level * 65536);

	if (len < 1)
		return level;
	fade.sum1 += in - fade.first[fade.pos];
	fade.first[fade.pos] = in;
	fade.sum2 += fade.sum1 - fade.second[fade.pos];
	fade.second[fade.pos] = fade.sum1;
	fade.pos = (fade.pos + 1) % len;
	return fade.sum2 / (65536.0 * len * len);
}

/* The next sample of the effects, for a full-scale effect's amplitude `amp`. */
static double effects_sample(double amp)
{
	double l = mix_level(), a = fade_level(l), w = 2 * M_PI * cfg.freq / RATE, prev = st.phase, v;

	if (l > 0)
		st.last_active = st.now;
	if (a > 0) {
		st.tail_amp = amp * a;
		v = st.tail_amp * sin(st.phase);
		st.phase += w;
		if (st.phase > 2 * M_PI)
			st.phase -= 2 * M_PI;
		return v;
	}
	/* Without a fade, end on a zero crossing: let the current half cycle finish. */
	if (cfg.fade <= 0 && st.phase != 0 && st.now - st.last_active < RATE / cfg.freq) {
		v = st.tail_amp * sin(st.phase);
		st.phase += w;
		if ((prev < M_PI && st.phase >= M_PI) || st.phase >= 2 * M_PI)
			st.phase = 0;
		return v;
	}
	st.phase = 0;
	return 0;
}

/* ---- finding the actuator's channel ---------------------------------- */

static void stream_stop(void);

/*
 * The card's internal playback node with every channel: an Audio/Sink/Internal
 * node (the UCM split's hardware node, which no mixer lists) of a card with
 * the padded haptics layout. Its last channel position is the actuator's.
 */
static bool haptic_node(const struct spa_dict *props, uint32_t *position)
{
	const char *class = spa_dict_lookup(props, PW_KEY_MEDIA_CLASS);
	const char *comp = spa_dict_lookup(props, "alsa.components");
	const char *pos = spa_dict_lookup(props, SPA_KEY_AUDIO_POSITION);
	const char *name = spa_dict_lookup(props, PW_KEY_NODE_NAME);
	uint32_t ch[SPA_AUDIO_MAX_CHANNELS], n = 0, channels = 0;

	if (cfg.target) {
		/* --target: that node, its last channel */
		if (!name || strcmp(name, cfg.target))
			return false;
	} else if (!class || strcmp(class, "Audio/Sink/Internal") ||
		   !comp || !(comp = strstr(comp, HAPTIC_COMPONENT))) {
		return false;
	} else {
		channels = strtoul(comp + strlen(HAPTIC_COMPONENT), NULL, 10);
	}
	if (!pos || spa_audio_parse_position(pos, strlen(pos), ch, &n) < 0 || n == 0 ||
	    (!cfg.target && n != channels))
		return false;
	*position = ch[n - 1];
	return true;
}

/*
 * A registry global carries only a few of a node's properties: bind each new
 * node once, read its full properties from the first info event, and let it
 * go again, so later state changes of nodes don't wake us. Only the speakers
 * of a card with the haptics layout stay bound, for when they start and stop.
 */
struct probe {
	struct spa_list link;
	uint32_t id;
	bool done;
	bool speakers;
	bool running;
	char path[64];		/* the speakers' PCM */
	struct pw_proxy *proxy;
	struct spa_hook listener;
};

static struct spa_list probes = SPA_LIST_INIT(&probes);

/* Not from inside the proxy's own event: the core's next "done" frees it. */
static void probe_done(struct probe *pr)
{
	spa_hook_remove(&pr->listener);
	pr->done = true;
	pw_core_sync(st.core, PW_ID_CORE, 0);
}

static void on_core_done(void *data, uint32_t id, int seq)
{
	struct probe *pr, *t;

	spa_list_for_each_safe(pr, t, &probes, link) {
		if (!pr->done)
			continue;
		spa_list_remove(&pr->link);
		pw_proxy_destroy(pr->proxy);
		free(pr);
	}
}

static const struct pw_core_events core_events = {
	PW_VERSION_CORE_EVENTS,
	.done = on_core_done,
};

/* Whether sound plays on the PCM that carries the actuator. */
static bool speakers_playing(void)
{
	struct probe *pr;

	spa_list_for_each(pr, &probes, link)
		if (pr->speakers && pr->running && !strcmp(pr->path, st.node_path))
			return true;
	return false;
}

static bool speakers_node(const struct spa_dict *props)
{
	const char *class = spa_dict_lookup(props, PW_KEY_MEDIA_CLASS);
	const char *comp = spa_dict_lookup(props, "alsa.components");

	return class && !strcmp(class, "Audio/Sink") && comp && strstr(comp, HAPTIC_COMPONENT) &&
	       spa_dict_lookup(props, "api.alsa.path");
}

static void on_node_info(void *data, const struct pw_node_info *info)
{
	struct probe *pr = data;
	const char *name, *path;
	uint32_t position;

	pr->running = info->state == PW_NODE_STATE_RUNNING;
	if (pr->speakers)
		return;
	if (info->props && haptic_node(info->props, &position) &&
	    (name = spa_dict_lookup(info->props, PW_KEY_NODE_NAME))) {
		st.node_id = pr->id;
		st.position = position;
		snprintf(st.node_name, sizeof(st.node_name), "%s", name);
		path = spa_dict_lookup(info->props, "api.alsa.path");
		snprintf(st.node_path, sizeof(st.node_path), "%s", path ? path : "");
		fprintf(stderr, "xr-hapticsd: playing into %s, channel %s\n", name,
			spa_type_audio_channel_to_short_name(position));
	} else if (info->props && speakers_node(info->props)) {
		snprintf(pr->path, sizeof(pr->path), "%s",
			 spa_dict_lookup(info->props, "api.alsa.path"));
		pr->speakers = true;
		return;
	}
	probe_done(pr);
}

static const struct pw_node_events node_events = {
	PW_VERSION_NODE_EVENTS,
	.info = on_node_info,
};

static void on_global(void *data, uint32_t id, uint32_t permissions, const char *type,
		      uint32_t version, const struct spa_dict *props)
{
	const char *class = props ? spa_dict_lookup(props, PW_KEY_MEDIA_CLASS) : NULL;
	struct probe *pr;

	/* Only sinks can carry the actuator: skip streams, sources and the rest. */
	if (strcmp(type, PW_TYPE_INTERFACE_Node) || !class || strncmp(class, "Audio/Sink", 10))
		return;
	pr = calloc(1, sizeof(*pr));
	if (!pr)
		return;
	pr->id = id;
	pr->proxy = pw_registry_bind(st.registry, id, PW_TYPE_INTERFACE_Node, PW_VERSION_NODE, 0);
	if (!pr->proxy) {
		free(pr);
		return;
	}
	pw_proxy_add_object_listener(pr->proxy, &pr->listener, &node_events, pr);
	spa_list_append(&probes, &pr->link);
}

static void on_global_remove(void *data, uint32_t id)
{
	struct probe *pr, *t;

	spa_list_for_each_safe(pr, t, &probes, link) {
		if (pr->id != id || !pr->speakers)
			continue;
		spa_hook_remove(&pr->listener);
		spa_list_remove(&pr->link);
		pw_proxy_destroy(pr->proxy);
		free(pr);
	}
	if (id != st.node_id)
		return;
	dbg("%s is gone\n", st.node_name);
	st.node_id = SPA_ID_INVALID;
	stream_stop();
}

static const struct pw_registry_events registry_events = {
	PW_VERSION_REGISTRY_EVENTS,
	.global = on_global,
	.global_remove = on_global_remove,
};

/* ---- PipeWire stream -------------------------------------------------- */

static void idle_arm(bool on);

static void on_process(void *data)
{
	struct pw_buffer *b = pw_stream_dequeue_buffer(st.stream);
	double amp = pow(10, cfg.max_db / 20);
	struct spa_buffer *buf;
	uint32_t n, stride;
	float *out;

	if (!b)
		return;
	buf = b->buffer;
	out = buf->datas[0].data;
	if (!out) {
		/* nothing to write into: hand the buffer back all the same */
		pw_stream_queue_buffer(st.stream, b);
		return;
	}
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
		float v = effects_sample(amp);

		for (int c = 0; c < st.channels; c++)
			out[i * st.channels + c] = c == 0 ? v : 0;
		st.now++;
	}
	buf->datas[0].chunk->offset = 0;
	buf->datas[0].chunk->stride = stride;
	buf->datas[0].chunk->size = n * stride;
	pw_stream_queue_buffer(st.stream, b);

	/* The last effect has ended (with its tail): start the idle countdown. */
	if (!any_playing() && st.phase == 0)
		idle_arm(true);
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
	int res;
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
				  /* our level is the vibration strength: don't let
				   * stream-restore or the role change it */
				  "state.restore-props", "false",
				  NULL);
	/* One channel, at the actuator's position, linked to that channel only. */
	info.channels = 1;
	info.position[0] = st.position;
	pw_properties_set(props, PW_KEY_TARGET_OBJECT, st.node_name);
	pw_properties_set(props, "stream.dont-remix", "true");
	/* only ever the actuator, never the speakers */
	pw_properties_set(props, "node.dont-fallback", "true");
	pw_properties_set(props, "node.dont-move", "true");
	st.short_cycles = !speakers_playing();
	if (st.short_cycles)
		pw_properties_set(props, PW_KEY_NODE_LATENCY, SHORT_CYCLES);
	st.channels = info.channels;

	st.stream = pw_stream_new(st.core, "Taptic Engine", props);
	if (!st.stream)
		return -errno;
	pw_stream_add_listener(st.stream, &st.stream_listener, &stream_events, NULL);
	params[0] = spa_format_audio_raw_build(&bld, SPA_PARAM_EnumFormat, &info);
	res = pw_stream_connect(st.stream, PW_DIRECTION_OUTPUT, PW_ID_ANY,
				PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_MAP_BUFFERS,
				params, 1);
	if (res < 0) {
		/* drop it, so the next effect tries again */
		pw_stream_destroy(st.stream);
		st.stream = NULL;
	}
	return res;
}

static void stream_start(void)
{
	if (st.node_id == SPA_ID_INVALID) {
		dbg("no node carries the actuator\n");
		return;
	}
	if (!st.stream && stream_create() < 0) {
		fprintf(stderr, "xr-hapticsd: can't create the stream\n");
		return;
	}
	if (!st.short_cycles && !speakers_playing()) {
		/* the sound it was opened next to has stopped */
		pw_stream_update_properties(st.stream,
			&SPA_DICT_ITEMS(SPA_DICT_ITEM(PW_KEY_NODE_LATENCY, SHORT_CYCLES)));
		st.short_cycles = true;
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
	memset(&fade, 0, sizeof(fade));
	st.phase = 0;
	dbg("stream closed\n");
}

/*
 * One-shot: armed when the stream falls silent, disarmed when an effect
 * plays, so an idle daemon has no timer running at all.
 */
static void idle_arm(bool on)
{
	struct timespec t = { (time_t)cfg.idle_s,
			      (long)((cfg.idle_s - (time_t)cfg.idle_s) * 1e9) };

	if (on == st.idle_armed)
		return;
	st.idle_armed = on;
	pw_loop_update_timer(pw_main_loop_get_loop(st.loop), st.idle_timer,
			     on ? &t : NULL, NULL, false);
}

static void on_idle_timer(void *data, uint64_t expirations)
{
	st.idle_armed = false;
	/* the next silent cycle arms the timer again */
	if (st.short_cycles && speakers_playing())
		return;
	if (!any_playing())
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
		f->erased = false;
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
	if (er.effect_id < MAX_EFFECTS) {
		struct effect *f = &st.fx[er.effect_id];

		/*
		 * feedbackd stops and erases an effect as soon as its length has
		 * passed on its own clock. A short tap is then erased before our
		 * stream, still connecting, has rendered any of it: let a play
		 * that ff_play() left to finish run out (it never runs longer
		 * than the client let it), and free it then.
		 */
		if (f->used && f->repeat > 0 && f->end > st.now)
			f->erased = true;
		else
			f->used = false;
		dbg("erase %d%s\n", er.effect_id, f->erased ? " (after its play)" : "");
	}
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
		 * finite length finish, stop endless ones now, and drop a play
		 * still waiting out its delay.
		 */
		if (f->repeat > 0 && f->e.replay.length && st.now >= f->start) {
			struct timespec ts;
			uint64_t ran, len = ms(f->e.replay.length);

			/*
			 * ... but no longer than the client let it run, so a
			 * play stopped early still ends early: the stream's
			 * start-up delay is made up, the length is not stretched.
			 */
			clock_gettime(CLOCK_MONOTONIC, &ts);
			ran = ((uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec - f->played_ns) *
			      RATE / 1000000000;
			f->repeat = 1;
			f->end = f->start + (ran < len ? ran : len);
			if (f->end <= st.now)
				f->repeat = 0;
		} else {
			f->repeat = 0;
		}
		return;
	}
	f->repeat = value;
	f->end = 0;
	{
		struct timespec ts;

		clock_gettime(CLOCK_MONOTONIC, &ts);
		f->played_ns = (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
	}
	idle_arm(false);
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
	       "  (a board's settings come first: " BOARD_CONF_DIR "/<compatible>.conf)\n"
	       "  -t, --target NODE   play into the last channel of this node (default: the\n"
	       "                      internal node of a card with " HAPTIC_COMPONENT "N)\n"
	       "  -f, --freq HZ       carrier frequency (default %.0f)\n"
	       "  -l, --level DBFS    level of a full-scale effect (default %.0f, max -3)\n"
	       "  -i, --idle S        close the stream after S idle seconds (default %.0f)\n"
	       "  -F, --fade PERIODS  let effects start and end over this many periods (default %.0f)\n"
	       "  -n, --name NAME     input device name (default %s)\n"
	       "  -v, --verbose\n",
	       cfg.freq, cfg.max_db, cfg.idle_s, cfg.fade, cfg.name);
}

int main(int argc, char **argv)
{
	static const struct option opts[] = {
		{ "target", required_argument, NULL, 't' },
		{ "freq", required_argument, NULL, 'f' },
		{ "level", required_argument, NULL, 'l' },
		{ "idle", required_argument, NULL, 'i' },
		{ "fade", required_argument, NULL, 'F' },
		{ "name", required_argument, NULL, 'n' },
		{ "verbose", no_argument, NULL, 'v' },
		{ "help", no_argument, NULL, 'h' },
		{ 0 }
	};
	int c;

	board_conf();
	while ((c = getopt_long(argc, argv, "t:f:l:i:F:n:vh", opts, NULL)) != -1) {
		switch (c) {
		case 't': cfg.target = optarg; break;
		case 'f': cfg.freq = atof(optarg); break;
		case 'l': cfg.max_db = atof(optarg); break;
		case 'i': cfg.idle_s = atof(optarg); break;
		case 'F': cfg.fade = atof(optarg); break;
		case 'n': cfg.name = optarg; break;
		case 'v': cfg.verbose++; break;
		case 'h': usage(); return 0;
		default: usage(); return 2;
		}
	}
	if (cfg.max_db > -3)
		cfg.max_db = -3;
	cfg.fade = fmin(fmax(cfg.fade, 0), 8);
	if (cfg.idle_s <= 0)
		cfg.idle_s = 0.001;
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
	pw_core_add_listener(st.core, &st.core_listener, &core_events, NULL);
	st.registry = pw_core_get_registry(st.core, PW_VERSION_REGISTRY, 0);
	pw_registry_add_listener(st.registry, &st.registry_listener, &registry_events, NULL);
	st.ufd = uinput_create();
	if (st.ufd < 0)
		return 1;

	struct pw_loop *l = pw_main_loop_get_loop(st.loop);
	st.uinput_src = pw_loop_add_io(l, st.ufd, SPA_IO_IN, false, on_uinput, NULL);
	st.idle_timer = pw_loop_add_timer(l, on_idle_timer, NULL);
	pw_loop_add_signal(l, SIGINT, on_signal, NULL);
	pw_loop_add_signal(l, SIGTERM, on_signal, NULL);

	fprintf(stderr, "xr-hapticsd: %s, %.0f Hz, %.0f dBFS%s%s%s\n", cfg.name, cfg.freq, cfg.max_db,
		cfg.board[0] ? " (" : "", cfg.board, cfg.board[0] ? ".conf)" : "");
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
