/* SPDX-License-Identifier: GPL-2.0-or-later
 * One LADSPA node per CS42L75 microphone, hosted by WirePlumber. Keep all
 * three EQ stages, the gain and the limiter in one callback so the graph
 * needs no intermediate audio buffers. Instances never share filter state.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#ifdef __aarch64__
#include <arm_neon.h>
#endif

#include "cs42l75-ladspa.h"

struct section {
    float b0, b1, b2, a1, a2;
};

/* Normalised biquad coefficients at 48 kHz, Q = 0.707107. Frequencies
 * are divided by Nyquist in float before evaluating the cookbook formulae
 * in double and rounding to float, as in PipeWire's built-in filters.
 * Each row is { b0, b1, b2, a1, a2 } with a0 = 1.
 */
static const struct section high_pass = {  /* 95 Hz */
    0.991245329f, -1.98249066f, 0.991245329f, -1.98241401f, 0.98256731f
};
static const struct section high_shelf = {  /* 3800 Hz, -4.5 dB */
    0.651109159f, -0.799644172f, 0.294377774f, -1.39194512f, 0.537787914f
};
static const struct section low_pass = {  /* 12000 Hz */
    0.292893261f, 0.585786521f, 0.292893261f, -7.17381584e-17f, 0.171573028f
};

struct delay {
    float x1, x2;
};

struct microphone {
    float *input, *output;
    struct delay state[3];
};

static LADSPA_Handle create(const LADSPA_Descriptor *descriptor, unsigned long rate)
{
    (void)descriptor;
    /* The capture policy pins the array and the graph to 48 kHz. */
    return rate == 48000 ? calloc(1, sizeof(struct microphone)) : NULL;
}

static void connect_port(LADSPA_Handle handle, unsigned long port, float *data)
{
    struct microphone *mic = handle;
    if (port == 0)
        mic->input = data;
    if (port == 1)
        mic->output = data;
}

static void activate(LADSPA_Handle handle)
{
    struct microphone *mic = handle;
    memset(mic->state, 0, sizeof(mic->state));
}

static inline float filter(struct delay *d, const struct section *s, float x)
{
    float y = fmaf(x, s->b0, d->x1);
    d->x1 = fmaf(x, s->b1, -(s->a1 * y)) + d->x2;
    d->x2 = fmaf(x, s->b2, -(s->a2 * y));
    return y;
}

/* +35 dB in the same three rounded steps as the linear nodes, followed
 * by the soft limit x / (1 + (x / 0.8)^4)^(1/4). Keep a separate
 * reciprocal and multiply to match the original output sample for sample.
 */
static const float gain = 3.831186850f;  /* 10^(35/60) */
static const float knee = 2.44140625f; /* 1 / 0.8^4 */

static void boost(float *samples, unsigned long count)
{
    unsigned long i = 0;
#ifdef __aarch64__
    const float32x4_t one = vdupq_n_f32(1.0f);
    for (; count - i >= 4; i += 4) {
        float32x4_t v = vld1q_f32(samples + i);
        float32x4_t x = vmulq_n_f32(vmulq_n_f32(vmulq_n_f32(v, gain), gain), gain);
        float32x4_t fourth = vmulq_f32(vmulq_f32(vmulq_f32(x, x), x), x);
        float32x4_t term = vfmaq_n_f32(one, fourth, knee);
        vst1q_f32(samples + i, vmulq_f32(x, vdivq_f32(one, vsqrtq_f32(vsqrtq_f32(term)))));
    }
#endif
    for (; i < count; ++i) {
        float x = ((samples[i] * gain) * gain) * gain;
        float fourth = ((x * x) * x) * x;
        float term = fmaf(fourth, knee, 1.0f);
        samples[i] = x * (1.0f / sqrtf(sqrtf(term)));
    }
}

static void run(LADSPA_Handle handle, unsigned long count)
{
    struct microphone *mic = handle;
    const float *in = mic->input;
    float *out = mic->output;
    if (!count || !in || !out)
        return;

    /* Stagger the three recurrences by a sample each. Read before writing
     * for in-place buffers and drain both pending samples in this block. */
    struct delay a = mic->state[0], b = mic->state[1], c = mic->state[2];
    float second = filter(&b, &high_shelf, filter(&a, &high_pass, in[0]));
    if (count == 1) {
        out[0] = filter(&c, &low_pass, second);
    } else {
        float first = filter(&a, &high_pass, in[1]);
        for (unsigned long i = 2; i < count; ++i) {
            float feed = in[i];
            float y = filter(&c, &low_pass, second);
            second = filter(&b, &high_shelf, first);
            first = filter(&a, &high_pass, feed);
            out[i - 2] = y;
        }
        out[count - 2] = filter(&c, &low_pass, second);
        out[count - 1] = filter(&c, &low_pass, filter(&b, &high_shelf, first));
    }
    mic->state[0] = a;
    mic->state[1] = b;
    mic->state[2] = c;
    /* Clear subnormal and invalid history at the same block boundary. */
    for (int i = 0; i < 3; ++i) {
        if (!isnormal(mic->state[i].x1))
            mic->state[i].x1 = 0.0f;
        if (!isnormal(mic->state[i].x2))
            mic->state[i].x2 = 0.0f;
    }
    boost(out, count);
}

static const LADSPA_PortDescriptor ports[] = {
    LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO, LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO
};
static const LADSPA_PortRangeHint hints[2];
static const char *const names[] = { "Input", "Output" };

static const LADSPA_Descriptor descriptor = {
    /* Private to the package. The graph addresses it by absolute path and label. */
    .UniqueID = 0x43534d,
    .Label = "omarchy_cs42l75",
    .Name = "CS42L75 microphone at 48 kHz",
    .Maker = "Omarchy A",
    .Copyright = "GPL-2.0-or-later",
    .PortCount = 2,
    .PortDescriptors = ports,
    .PortNames = names,
    .PortRangeHints = hints,
    .instantiate = create,
    .connect_port = connect_port,
    .activate = activate,
    .run = run,
    .cleanup = free,
};

__attribute__((visibility("default")))
const LADSPA_Descriptor *ladspa_descriptor(unsigned long index)
{
    return index == 0 ? &descriptor : NULL;
}
