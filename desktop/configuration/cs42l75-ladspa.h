/* SPDX-License-Identifier: GPL-2.0-or-later
 * Public LADSPA 1.1 ABI (https://www.ladspa.org/ladspa_sdk/ladspa.h.txt).
 * PipeWire includes a LADSPA host, but the SDK is not part of the desktop
 * toolchain. Declare only the layout needed to export our two audio ports.
 */
#pragma once

#if defined(__has_include) && __has_include(<ladspa.h>)
#include <ladspa.h>
#else
typedef void *LADSPA_Handle;
typedef int LADSPA_PortDescriptor;
enum { LADSPA_PORT_INPUT = 1, LADSPA_PORT_OUTPUT = 2, LADSPA_PORT_AUDIO = 8 };

typedef struct {
    int flags;
    float lower, upper;
} LADSPA_PortRangeHint;

typedef struct _LADSPA_Descriptor LADSPA_Descriptor;
struct _LADSPA_Descriptor {
    unsigned long UniqueID;
    const char *Label;
    int Properties;
    const char *Name, *Maker, *Copyright;
    unsigned long PortCount;
    const LADSPA_PortDescriptor *PortDescriptors;
    const char *const *PortNames;
    const LADSPA_PortRangeHint *PortRangeHints;
    void *ImplementationData;
    LADSPA_Handle (*instantiate)(const LADSPA_Descriptor *, unsigned long);
    void (*connect_port)(LADSPA_Handle, unsigned long, float *);
    void (*activate)(LADSPA_Handle);
    void (*run)(LADSPA_Handle, unsigned long);
    void (*run_adding)(LADSPA_Handle, unsigned long);
    void (*set_run_adding_gain)(LADSPA_Handle, float);
    void (*deactivate)(LADSPA_Handle);
    void (*cleanup)(LADSPA_Handle);
};
#endif
