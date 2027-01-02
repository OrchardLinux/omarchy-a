/* Exercise the plug-in's public interface, including the very short final
 * blocks and shared buffers that a graph may pass to its last node. */
#include "cs42l75-ladspa.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

extern const LADSPA_Descriptor *ladspa_descriptor(unsigned long);
enum { RATE = 48000, N = 48000 };
static float input[N], whole[N], blocks[N], silence[N];

static double response(const LADSPA_Descriptor *d, LADSPA_Handle h, double hz)
{
    d->activate(h);
    for (unsigned i = 0; i < N; i++)
        input[i] = 0.001 * sin(6.283185307179586 * hz * i / RATE);
    d->connect_port(h, 0, input);
    d->connect_port(h, 1, whole);
    d->run(h, N);
    double x = 0, y = 0;
    for (unsigned i = N / 2; i < N; i++) {
        x += input[i] * input[i];
        y += whole[i] * whole[i];
    }
    return 10 * log10(y / x);
}

int main(void)
{
    const LADSPA_Descriptor *d = ladspa_descriptor(0);
    assert(d && !ladspa_descriptor(1) && d->PortCount == 2);
    assert(!strcmp(d->Label, "omarchy_cs42l75"));
    assert(d->PortDescriptors[0] == (LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO));
    assert(d->PortDescriptors[1] == (LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO));
    assert(!strcmp(d->PortNames[0], "Input") && !strcmp(d->PortNames[1], "Output"));
    assert(!d->instantiate(d, 44100));
    LADSPA_Handle a = d->instantiate(d, RATE), b = d->instantiate(d, RATE);
    assert(a && b && a != b);
    const double level = response(d, a, 1000);
    assert(level > 34.9 && level < 35.1);
    assert(response(d, a, 25) < level - 20);
    assert(response(d, a, 3800) < level - 2);
    assert(response(d, a, 18000) < level - 14);

    for (unsigned i = 0; i < N; i++)
        input[i] = blocks[i] = sin(0.23 * i) * (i % 101) / 100.0;
    d->activate(a);
    d->activate(b);
    d->connect_port(a, 0, input);
    d->connect_port(a, 1, whole);
    d->run(a, N);
    d->connect_port(b, 0, silence);
    d->connect_port(b, 1, silence);
    d->run(b, N);
    for (unsigned i = 0; i < N; i++) {
        assert(silence[i] == 0);
        assert(isfinite(whole[i]) && fabsf(whole[i]) < 0.800001f);
    }

    const unsigned sizes[] = { 1, 2, 3, 4, 5, 17, 23, 512, 1024, 8192 };
    for (unsigned n = 0, j = 0; n < N; ++j) {
        unsigned size = sizes[j % (sizeof sizes / sizeof sizes[0])];
        if (size > N - n)
            size = N - n;
        d->connect_port(b, 0, blocks + n);
        d->connect_port(b, 1, blocks + n);
        d->run(b, 0);
        d->run(b, size);
        n += size;
    }
    assert(memcmp(whole, blocks, sizeof whole) == 0);

    d->activate(a);
    d->connect_port(a, 0, silence);
    d->run(a, N);
    assert(memcmp(whole, silence, sizeof whole) == 0);
    d->cleanup(a);
    d->cleanup(b);
    printf("1 kHz: %.3f dB\n", level);
    return 0;
}
