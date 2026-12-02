#!/usr/bin/env python3
"""The microphone key: dictation's keysym and its recording wave (friendly-layout.py applies it).

The layouts' microphone key sends KEY_F24. The latin keymap names nothing on
F24, so it gets XF86Dictate there: labwc binds that to omarchy-dictation, and
a hardware keyboard's microphone-mute key (XF86AudioMicMute) stays its own.
While omarchy-dictation records ($XDG_RUNTIME_DIR/omarchy-dictation/recording)
the key shows a wave of five bars, redrawn after every frame and drawn
anti-aliased at sub-pixel heights so it moves smoothly; omarchy-keyboard
redraw (SIGRTMIN+1) starts and stops it. It is made up, not the real level.
"""
from pathlib import Path

KEYMAP_KEY = "        key <FK24>               {\t[     XF86Dictate ] };\\\n"

KEYBOARD_C = r'''/* Orchard: the microphone key's wave while omarchy-dictation records. */
#include <math.h>
#include <time.h>
#include <unistd.h>

bool
dictation_recording(void)
{
    static char path[512];
    if (!path[0]) {
        const char *run = getenv("XDG_RUNTIME_DIR");
        snprintf(path, sizeof(path), "%s/omarchy-dictation/recording", run ? run : "/tmp");
    }
    return access(path, F_OK) == 0;
}

void
dictation_draw(struct kbd *kb)
{
    if (!kb->layout || !kb->surf)
        return;
    struct key *k = kb->layout->keys;
    while (k->type != Last && !(k->type == Code && k->code == KEY_F24))
        k++;
    if (k->type == Last || k->w < 8 || k->h < 8)
        return;
    struct clr_scheme *scheme = &kb->schemes[k->scheme];
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    double t = ts.tv_sec % 100000 + ts.tv_nsec / 1e9;
    /* The key as it always looks, then the wave inside it. */
    draw_inset(kb->surf, k->x, k->y, k->w, k->h, KBD_KEY_BORDER, scheme->fg, scheme->rounding);
    /* Fractional coordinates in the already scaled context, anti-aliased:
     * whole logical pixels made the bars jump 2-4 device pixels at a time. */
    const int bars = 5;
    double s = kb->surf->scale > 0 ? kb->surf->scale : 1.0;
    double icon_w = k->w * 0.46, gap_ratio = 0.85;
    double bw = round(icon_w / (bars + (bars - 1) * gap_ratio) * s) / s;
    if (bw < 2.0 / s)
        bw = 2.0 / s;
    double gap = round(bw * gap_ratio * s) / s;
    double maxh = k->h * 0.40;
    double x0 = round((k->x + (k->w - (bars * bw + (bars - 1) * gap)) / 2.0) * s) / s;
    double cy = round((k->y + k->h / 2.0) * s) / s;
    cairo_t *cr = kb->surf->back_buffer->cairo;
    cairo_save(cr);
    cairo_set_operator(cr, CAIRO_OPERATOR_OVER);
    cairo_set_antialias(cr, CAIRO_ANTIALIAS_GOOD);
    Color c = scheme->high;
    cairo_set_source_rgba(cr, c.bgra[2] / 255.0, c.bgra[1] / 255.0, c.bgra[0] / 255.0, c.bgra[3] / 255.0);
    double r = bw / 2.0;
    for (int i = 0; i < bars; i++) {
        double mid = (bars - 1) / 2.0;
        double shape = 1.0 - 0.45 * fabs(i - mid) / mid;
        double wave = 0.5 + 0.5 * sin(t * 6.0 - i * 0.95);
        double drift = 0.5 + 0.5 * sin(t * 2.3 + i * 1.9);
        double level = shape * (0.28 + 0.72 * (0.7 * wave + 0.3 * drift));
        double h = maxh * level;
        if (h < bw)
            h = bw;
        /* A pill centred on a fixed line: both ends move together. */
        double x = x0 + i * (bw + gap), top = cy - h / 2.0, bottom = cy + h / 2.0;
        cairo_new_sub_path(cr);
        cairo_arc(cr, x + r, top + r, r, M_PI, 2 * M_PI);
        cairo_arc(cr, x + r, bottom - r, r, 0, M_PI);
        cairo_close_path(cr);
    }
    cairo_fill(cr);
    cairo_restore(cr);
}

'''


def replace_once(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path.name, old)
    path.write_text(text.replace(old, new))


def apply(source):
    source = Path(source)
    # The keysym, in the latin keymap only (every layout uses it).
    keymap = source / "keymap.mobintl.h"
    text = keymap.read_text()
    first = text.index('"xkb_keymap {')
    end = text.index('"xkb_keymap {', first + 1)
    latin = text[:end]
    anchor = "        key <FK23>               {\t[ XF86TouchpadOff ] };\\\n"
    assert latin.count(anchor) == 1 and "<FK24>               {" not in latin
    keymap.write_text(latin.replace(anchor, anchor + KEYMAP_KEY) + text[end:])

    anchor = "void\nkbd_switch_layout(struct kbd *kb, struct layout *l, size_t layer_index)\n{\n"
    replace_once(source / "keyboard.c", anchor, KEYBOARD_C + anchor)

    main = source / "main.c"
    replace_once(main, "static struct kbd keyboard;\n",
                 "static struct kbd keyboard;\n"
                 "bool dictation_recording(void);\nvoid dictation_draw(struct kbd *kb);\n")
    # While it records, wake every 16 ms (the frame callbacks pace the commits).
    replace_once(main,
                 "        poll(fds, 2, (animating || pending_source != DRAG_NONE) ? 16 : -1);\n"
                 "        animation_tick();\n",
                 "        bool dictating = !hidden && dictation_recording();\n"
                 "        poll(fds, 2, (animating || pending_source != DRAG_NONE || dictating) ? 16 : -1);\n"
                 "        animation_tick();\n"
                 "        if (!hidden && dictation_recording())\n"
                 "            dictation_draw(&keyboard);\n")
    replace_once(main, "    sigaddset(&signal_mask, SIGRTMIN);\n",
                 "    sigaddset(&signal_mask, SIGRTMIN);\n    sigaddset(&signal_mask, SIGRTMIN + 1);\n")
    # omarchy-keyboard redraw: the recording started or stopped.
    replace_once(main, "            else if (si.ssi_signo == SIGRTMIN)\n",
                 "            else if (si.ssi_signo == SIGRTMIN + 1) {\n"
                 "                if (!hidden && keyboard.layout)\n"
                 "                    kbd_draw_layout(&keyboard);\n"
                 "            }\n"
                 "            else if (si.ssi_signo == SIGRTMIN)\n")
