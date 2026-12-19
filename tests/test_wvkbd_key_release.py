"""wvkbd never leaves a virtual key pressed when a touch or pointer ends.

Applies the relevant hunks from desktop/keyboard/wvkbd-0.20.patch to the
upstream wvkbd v0.20 callback and keyboard.c skeletons, compiles the patched C
with `cc -std=c99 -Wall -Wextra -Werror` against a virtual-keyboard spy, and
verifies observable zwp_virtual_keyboard_v1 press/release streams across every
fault path (and that legitimate holds stay held).
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'desktop/keyboard/wvkbd-0.20.patch'


def parse_file_hunks(patch_text, filename):
    header = f'diff -rU0 a/{filename} b/{filename}'
    start = patch_text.index(header)
    next_diff = patch_text.find('\ndiff -rU0 ', start + 1)
    section = patch_text[start:next_diff if next_diff != -1 else len(patch_text)]
    hunks = []
    lines = section.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', lines[i])
        if not m:
            i += 1
            continue
        old_start = int(m.group(1))
        old_count = int(m.group(2)) if m.group(2) is not None else 1
        i += 1
        removed = []
        added = []
        while i < len(lines) and not lines[i].startswith('@@ '):
            line = lines[i]
            if line.startswith('-'):
                removed.append(line[1:])
            elif line.startswith('+'):
                added.append(line[1:])
            i += 1
        hunks.append((old_start, old_count, removed, added))
    return hunks


def apply_hunks_to_slice(start_line, upstream_text, hunks):
    """Apply unified-diff (-U0) hunks overlapping [start_line, end_line]."""
    orig_lines = upstream_text.splitlines()
    end_line = start_line + len(orig_lines) - 1
    out = []
    cursor = start_line
    for old_start, old_count, removed, added in hunks:
        if old_count == 0:
            # Insertion after a line within [start_line, end_line].
            if old_start < start_line or old_start > end_line:
                continue
            target = old_start + 1
            if target > cursor:
                out.extend(orig_lines[cursor - start_line:target - start_line])
                cursor = target
            out.extend(added)
        else:
            hunk_end = old_start + old_count - 1
            if hunk_end < start_line or old_start > end_line:
                continue
            assert old_start >= start_line and hunk_end <= end_line, (
                f'Hunk -{old_start},{old_count} crosses slice [{start_line}, {end_line}]')
            if old_start > cursor:
                out.extend(orig_lines[cursor - start_line:old_start - start_line])
            actual = orig_lines[old_start - start_line:old_start - start_line + old_count]
            assert actual == removed, f'Mismatch at line {old_start}:\n{actual}\n!=\n{removed}'
            out.extend(added)
            cursor = old_start + old_count
    if cursor <= end_line:
        out.extend(orig_lines[cursor - start_line:])
    return '\n'.join(out)


def extract_gesture_block(hunks):
    parts = []
    for s, c, _removed, added in hunks:
        if c == 0 and 136 <= s <= 139:
            parts.extend(added)
    text = '\n'.join(parts)
    assert 'enum drag_source' in text, 'gesture block not found in main.c hunks'
    return text


# Exact upstream wvkbd v0.20 slices (1-based start line, source text).
UPSTREAM_MAIN_CALLBACKS = (246, """\
void
wl_touch_down(void *data, struct wl_touch *wl_touch, uint32_t serial,
              uint32_t time, struct wl_surface *surface, int32_t id,
              wl_fixed_t x, wl_fixed_t y)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    struct key *next_key;
    uint32_t touch_x, touch_y;

    touch_x = wl_fixed_to_int(x);
    touch_y = wl_fixed_to_int(y);

    kbd_unpress_key(&keyboard, time);

    next_key = kbd_get_key(&keyboard, touch_x, touch_y);
    if (next_key) {
        kbd_press_key(&keyboard, next_key, time);
    } else if (keyboard.compose) {
        keyboard.compose = 0;
        kbd_switch_layout(&keyboard, keyboard.prevlayout,
                          keyboard.last_abc_index);
    }
}

void
wl_touch_up(void *data, struct wl_touch *wl_touch, uint32_t serial,
            uint32_t time, int32_t id)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    kbd_release_key(&keyboard, time);
}

void
wl_touch_motion(void *data, struct wl_touch *wl_touch, uint32_t time,
                int32_t id, wl_fixed_t x, wl_fixed_t y)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    uint32_t touch_x, touch_y;

    touch_x = wl_fixed_to_int(x);
    touch_y = wl_fixed_to_int(y);

    kbd_motion_key(&keyboard, time, touch_x, touch_y);
}

void
wl_touch_frame(void *data, struct wl_touch *wl_touch)
{
}

void
wl_touch_cancel(void *data, struct wl_touch *wl_touch)
{
}

void
wl_touch_shape(void *data, struct wl_touch *wl_touch, int32_t id,
               wl_fixed_t major, wl_fixed_t minor)
{
}

void
wl_touch_orientation(void *data, struct wl_touch *wl_touch, int32_t id,
                     wl_fixed_t orientation)
{
}

void
wl_pointer_enter(void *data, struct wl_pointer *wl_pointer, uint32_t serial,
                 struct wl_surface *surface, wl_fixed_t surface_x,
                 wl_fixed_t surface_y)
{
}

void
wl_pointer_leave(void *data, struct wl_pointer *wl_pointer, uint32_t serial,
                 struct wl_surface *surface)
{
    cur_x = cur_y = -1;
}

void
wl_pointer_motion(void *data, struct wl_pointer *wl_pointer, uint32_t time,
                  wl_fixed_t surface_x, wl_fixed_t surface_y)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    cur_x = wl_fixed_to_int(surface_x);
    cur_y = wl_fixed_to_int(surface_y);

    if (cur_press) {
        kbd_motion_key(&keyboard, time, cur_x, cur_y);
    }
}

void
wl_pointer_button(void *data, struct wl_pointer *wl_pointer, uint32_t serial,
                  uint32_t time, uint32_t button, uint32_t state)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    struct key *next_key;
    cur_press = state == WL_POINTER_BUTTON_STATE_PRESSED;

    if (cur_press) {
        kbd_unpress_key(&keyboard, time);
    } else {
        kbd_release_key(&keyboard, time);
    }

    if (cur_press && cur_x >= 0 && cur_y >= 0) {
        next_key = kbd_get_key(&keyboard, cur_x, cur_y);
        if (next_key) {
            kbd_press_key(&keyboard, next_key, time);
        } else if (keyboard.compose) {
            keyboard.compose = 0;
            kbd_switch_layout(&keyboard, keyboard.prevlayout,
                              keyboard.last_abc_index);
        }
    }
}

void
wl_pointer_axis(void *data, struct wl_pointer *wl_pointer, uint32_t time,
                uint32_t axis, wl_fixed_t value)
{
    if(!layer_surface_configured || !popup_xdg_surface_configured) {
        return;
    }

    kbd_next_layer(&keyboard, NULL, (value >= 0));
}

void
seat_handle_capabilities(void *data, struct wl_seat *wl_seat,
                         enum wl_seat_capability caps)
{
    if ((caps & WL_SEAT_CAPABILITY_POINTER)) {
        if (pointer == NULL) {
            pointer = wl_seat_get_pointer(wl_seat);
            wl_pointer_add_listener(pointer, &pointer_listener, NULL);
        }
    } else {
        if (pointer != NULL) {
            wl_pointer_destroy(pointer);
            pointer = NULL;
        }
    }
    if ((caps & WL_SEAT_CAPABILITY_TOUCH)) {
        if (touch == NULL) {
            touch = wl_seat_get_touch(wl_seat);
            wl_touch_add_listener(touch, &touch_listener, NULL);
        }
    } else {
        if (touch != NULL) {
            wl_touch_destroy(touch);
            touch = NULL;
        }
    }
}""")

UPSTREAM_LAYER_CLOSED = (644, """\
void
layer_surface_closed(void *data, struct zwlr_layer_surface_v1 *surface)
{
    zwlr_layer_surface_v1_destroy(surface);
    wl_surface_destroy(draw_surf.surf);
    run_display = false;
}""")

UPSTREAM_HIDE = (719, """\
void
hide()
{
    if (!layer_surface) {
        return;
    }

    if (wfs_draw_surf) {
        wp_fractional_scale_v1_destroy(wfs_draw_surf);
        wfs_draw_surf = NULL;
    }
    if (draw_surf_viewport) {
        wp_viewport_destroy(draw_surf_viewport);
        draw_surf_viewport = NULL;
    }
    if (popup_xdg_popup) {
        xdg_popup_destroy(popup_xdg_popup);
        popup_xdg_popup = NULL;
    }
    if (popup_xdg_surface) {
        xdg_surface_destroy(popup_xdg_surface);
        popup_xdg_surface = NULL;
    }
    if (popup_draw_surf.surf) {
        wl_surface_destroy(popup_draw_surf.surf);
        popup_draw_surf.surf = NULL;
    }

    zwlr_layer_surface_v1_destroy(layer_surface);
    layer_surface = NULL;
    layer_surface_configured = false;

    // Cancel pending frame callback before destroying surface
    if (draw_surf.frame_cb) {
        wl_callback_destroy(draw_surf.frame_cb);
        draw_surf.frame_cb = NULL;
    }

    wl_surface_destroy(draw_surf.surf);
    draw_surf.attached = false;

    hidden = true;
}""")

UPSTREAM_MAIN_LOOP = (1183, """\
    while (run_display) {
        wl_display_flush(display);
        poll(fds, 2, -1);

        if (fds[WAYLAND_FD].revents & POLLIN)
            wl_display_dispatch(display);
        if (fds[WAYLAND_FD].revents & POLLERR) {
            die("Exceptional condition on wayland socket.\\n");
        }
        if (fds[WAYLAND_FD].revents & POLLHUP) {
            die("Wayland socket has been disconnected.\\n");
        }

        if (fds[SIGNAL_FD].revents & POLLIN) {
            struct signalfd_siginfo si;

            if (read(fds[SIGNAL_FD].fd, &si, sizeof(si)) != sizeof(si))
                fprintf(stderr, "Signal read error: %d", errno);
            else if (si.ssi_signo == SIGUSR1)
                hide();
            else if (si.ssi_signo == SIGUSR2)
                show();
            else if (si.ssi_signo == SIGRTMIN)
                toggle_visibility();
            else if (si.ssi_signo == SIGPIPE)
                pipewarn();
        }
    }""")

UPSTREAM_KBD_RELEASE = (277, """\
void
zwp_virtual_keyboard_v1_key_mods(struct zwp_virtual_keyboard_v1 *vkbd, uint32_t time, uint32_t mods, enum wl_keyboard_key_state state)
{
    if ((mods & Shift) == Shift)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_LEFTSHIFT, state);
    if ((mods & CapsLock) == CapsLock)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_CAPSLOCK, state);
    if ((mods & Ctrl) == Ctrl)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_LEFTCTRL, state);
    if ((mods & Alt) == Alt)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_LEFTALT, state);
    if ((mods & Super) == Super)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_LEFTMETA, state);
    if ((mods & AltGr) == AltGr)
        zwp_virtual_keyboard_v1_key(vkbd, time, KEY_RIGHTALT, state);
}

void
kbd_unpress_key(struct kbd *kb, uint32_t time)
{
    bool unlatch_shift, unlatch_ctrl, unlatch_alt, unlatch_super, unlatch_altgr, unlatch_tab;
    unlatch_shift = unlatch_ctrl = unlatch_alt = unlatch_super = unlatch_altgr = unlatch_tab = false;
    if (kb->last_press) {
        unlatch_shift = (kb->mods & Shift) == Shift;
        unlatch_ctrl = (kb->mods & Ctrl) == Ctrl;
        unlatch_alt = (kb->mods & Alt) == Alt;
        unlatch_super = (kb->mods & Super) == Super;
        unlatch_altgr = (kb->mods & AltGr) == AltGr;

        if (kb->last_press->type == Copy) {
            if (kb->debug) fprintf(stderr, "release copy key (unlatch_shift=%d, mods=%d)\\n", unlatch_shift, kb->mods);
            zwp_virtual_keyboard_v1_key(kb->vkbd, time, 127, // COMP key
                                        WL_KEYBOARD_KEY_STATE_RELEASED);
        } else {
            if (kb->debug) fprintf(stderr, "release key %d", kb->last_press->code);
            if ((kb->shift_space_is_tab) && (kb->last_press->code == KEY_SPACE) && (unlatch_shift)) {
                // shift + space is tab
                unlatch_shift = false;
                unlatch_tab = true;
                kb->mods ^= Shift;
                zwp_virtual_keyboard_v1_key(kb->vkbd, time, KEY_TAB,
                                            WL_KEYBOARD_KEY_STATE_RELEASED);
            } else {
                zwp_virtual_keyboard_v1_key(kb->vkbd, time,
                                            kb->last_press->code,
                                            WL_KEYBOARD_KEY_STATE_RELEASED);
            }
        }

        if (unlatch_shift) {
            if (kb->debug) fprintf(stderr, "unlatch shift");
            kb->mods ^= Shift;
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, Shift, WL_KEYBOARD_KEY_STATE_RELEASED);
        }
        if (unlatch_ctrl) {
            kb->mods ^= Ctrl;
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, Ctrl, WL_KEYBOARD_KEY_STATE_RELEASED);
        }
        if (unlatch_alt) {
            kb->mods ^= Alt;
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, Alt, WL_KEYBOARD_KEY_STATE_RELEASED);
        }
        if (unlatch_super) {
            kb->mods ^= Super;
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, Super, WL_KEYBOARD_KEY_STATE_RELEASED);
        }
        if (unlatch_altgr) {
            kb->mods ^= AltGr;
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, AltGr, WL_KEYBOARD_KEY_STATE_RELEASED);
        }

        if (unlatch_shift||unlatch_ctrl||unlatch_alt||unlatch_super||unlatch_altgr||unlatch_tab) {
            zwp_virtual_keyboard_v1_modifiers(kb->vkbd, kb->mods, 0, 0, 0);
        }

        if (kb->compose >= 2) {
            kb->compose = 0;
            kbd_switch_layout(kb, kb->last_abc_layout, kb->last_abc_index);
        } else if (unlatch_shift||unlatch_ctrl||unlatch_alt||unlatch_super||unlatch_altgr||unlatch_tab) {
            kbd_draw_layout(kb);
        } else {
            kbd_draw_key(kb, kb->last_press, Unpress);
        }

        kb->last_press = NULL;
    }
}

void
kbd_release_key(struct kbd *kb, uint32_t time)
{
    kbd_unpress_key(kb, time);
    if (kb->print_intersect && kb->last_swipe) {
        printf("\\n");
        // Important so autocompleted words get typed in time
        fflush(stdout);
        kbd_draw_layout(kb);
        kb->last_swipe = NULL;
    }

    kbd_clear_last_popup(kb);
}""")

UPSTREAM_KBD_DRAW = (618, """\

void
kbd_clear_last_popup(struct kbd *kb)
{
    if (kb->last_popup_w && kb->last_popup_h) {
        drw_do_clear(kb->popup_surf, kb->last_popup_x, kb->last_popup_y,
                     kb->last_popup_w, kb->last_popup_h);
        kb->last_popup_w = kb->last_popup_h = 0;
    }
}

void
kbd_draw_key(struct kbd *kb, struct key *k, enum key_draw_type type)
{
    const char *label = ((kb->mods & Shift)||((kb->mods & CapsLock) &&\x20
        strlen(k->label) == 1 && isalpha(k->label[0]))) ? k->shift_label : k->label;
    if (kb->debug)
        fprintf(stderr, "Draw key +%d+%d %dx%d -> %s\\n", k->x, k->y, k->w, k->h,
                label);
    struct clr_scheme *scheme = &kb->schemes[k->scheme];

    switch (type) {
    case None:
    case Unpress:
        draw_inset(kb->surf, k->x, k->y, k->w, k->h, KBD_KEY_BORDER,
                   scheme->fg, scheme->rounding);
        drw_draw_text(kb->surf, scheme->text, k->x, k->y, k->w, k->h,
                  KBD_KEY_BORDER, label, scheme->font_description);
        break;
    case Press:
        draw_inset(kb->surf, k->x, k->y, k->w, k->h, KBD_KEY_BORDER,
                   kb->show_highlight ? scheme->high : scheme->fg,
                   scheme->rounding);
        drw_draw_text(kb->surf,
                  kb->show_highlight ? scheme->text_press : scheme->text,
                  k->x, k->y, k->w, k->h, KBD_KEY_BORDER, label,
                  scheme->font_description);
        break;
    case Swipe:
        draw_over_inset(kb->surf, k->x, k->y, k->w, k->h, KBD_KEY_BORDER,
                        scheme->swipe, scheme->rounding);
        drw_draw_text(kb->surf, scheme->text_swipe, k->x, k->y, k->w, k->h,
                  KBD_KEY_BORDER, label, scheme->font_description);
        break;
    default:
        drw_draw_text(kb->surf, scheme->text, k->x, k->y, k->w, k->h,
                  KBD_KEY_BORDER, label, scheme->font_description);
    }


    if (kb->show_popup && (type == Press || type == Unpress)) {
        kbd_clear_last_popup(kb);

        kb->last_popup_x = k->x;
        kb->last_popup_y = kb->h + k->y - k->h;
        kb->last_popup_w = k->w;
        kb->last_popup_h = k->h;

        drw_fill_rectangle(kb->popup_surf, scheme->bg, k->x,
                           kb->last_popup_y, k->w, k->h, scheme->rounding);
        draw_inset(kb->popup_surf, k->x, kb->last_popup_y, k->w, k->h,
                   KBD_KEY_BORDER,
                   kb->show_highlight ? scheme->high : scheme->fg,
                   scheme->rounding);
        drw_draw_text(kb->popup_surf,
                      kb->show_highlight ? scheme->text_press : scheme->text,
                      k->x, kb->last_popup_y, k->w, k->h, KBD_KEY_BORDER, label,
                      scheme->font_description);
    }
}""")


HARNESS_PREFIX = r'''
#include <assert.h>
#include <ctype.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum wl_keyboard_key_state {
    WL_KEYBOARD_KEY_STATE_RELEASED = 0,
    WL_KEYBOARD_KEY_STATE_PRESSED = 1,
};
enum wl_seat_capability {
    WL_SEAT_CAPABILITY_POINTER = 1,
    WL_SEAT_CAPABILITY_KEYBOARD = 2,
    WL_SEAT_CAPABILITY_TOUCH = 4,
};
enum {
    BTN_LEFT = 0x110,
    WL_POINTER_BUTTON_STATE_RELEASED = 0,
    WL_POINTER_BUTTON_STATE_PRESSED = 1,
};
enum {
    KEY_1 = 2, KEY_2 = 3, KEY_EQUAL = 13, KEY_BACKSPACE = 14, KEY_TAB = 15,
    KEY_Q = 16, KEY_E = 18, KEY_RIGHTBRACE = 27, KEY_LEFTCTRL = 29,
    KEY_A = 30, KEY_GRAVE = 41, KEY_LEFTSHIFT = 42, KEY_BACKSLASH = 43,
    KEY_M = 50, KEY_SLASH = 53, KEY_KPASTERISK = 55, KEY_LEFTALT = 56,
    KEY_SPACE = 57, KEY_CAPSLOCK = 58, KEY_KP7 = 71, KEY_KPDOT = 83,
    KEY_102ND = 86, KEY_KPSLASH = 98, KEY_RIGHTALT = 100, KEY_KPEQUAL = 117,
    KEY_KPCOMMA = 121, KEY_LEFTMETA = 125,
};
#define KBD_KEY_BORDER 2
enum key_type { Pad = 0, Code = 1, Mod = 2, Copy = 3, Layout = 4, EndRow = 5, Last = 6 };
enum key_modifier_type {
    NoMod = 0, Shift = 1, CapsLock = 2, Ctrl = 4, Alt = 8, Super = 64, AltGr = 128,
};
enum key_draw_type { None = 0, Press = 1, Unpress = 2, Swipe = 3 };

struct wl_display { int unused; };
struct wl_seat { int unused; };
struct wl_touch { int unused; };
struct wl_pointer { int unused; };
struct wl_surface { int unused; };
struct wl_callback { int unused; };
struct zwlr_layer_surface_v1 { int unused; };
struct wp_fractional_scale_v1 { int unused; };
struct wp_viewport { int unused; };
struct xdg_popup { int unused; };
struct xdg_surface { int unused; };
struct zwp_virtual_keyboard_v1 { int unused; };
struct wl_touch_listener { int unused; };
struct wl_pointer_listener { int unused; };
struct pollfd { int fd; short events; short revents; };
struct signalfd_siginfo { uint32_t ssi_signo; };
#define POLLIN 1
#define POLLERR 8
#define POLLHUP 16
#ifndef SIGUSR1
#define SIGUSR1 10
#endif
#ifndef SIGUSR2
#define SIGUSR2 12
#endif
#ifndef SIGRTMIN
#define SIGRTMIN 34
#endif
#ifndef SIGPIPE
#define SIGPIPE 13
#endif
#define die(...) do { fprintf(stderr, __VA_ARGS__); exit(99); } while (0)

typedef int32_t wl_fixed_t;
static int wl_fixed_to_int(wl_fixed_t v) { return v / 256; }

struct clr_scheme {
    uint32_t fg, bg, high, swipe, text, text_press, text_swipe;
    int rounding;
    void *font_description;
};
struct drwbuf { void *cairo; };
struct drwsurf {
    struct wl_surface *surf;
    struct wl_callback *frame_cb;
    bool attached;
    struct drwbuf *back_buffer;
};
struct layout { int unused; };
struct key {
    const char *label;
    const char *shift_label;
    enum key_type type;
    uint32_t code;
    uint32_t code_mod;
    bool reset_mod;
    uint32_t scheme;
    uint32_t x, y, w, h;
};
struct kbd {
    bool debug, print_intersect, shift_space_is_tab, show_popup, show_highlight, exclusive;
    uint8_t mods;
    int compose;
    uint32_t h;
    size_t last_abc_index;
    struct clr_scheme *schemes;
    struct layout *prevlayout, *last_abc_layout;
    struct key *last_press, *last_swipe;
    uint32_t last_popup_x, last_popup_y, last_popup_w, last_popup_h;
    struct drwsurf *surf, *popup_surf;
    struct zwp_virtual_keyboard_v1 *vkbd;
};

/* Virtual keyboard event spy */
struct vkbd_event {
    uint32_t time;
    uint32_t code;
    enum wl_keyboard_key_state state;
};
static struct vkbd_event vkbd_events[64];
static int vkbd_event_count;
static uint32_t last_mods_sent;
static int mods_sent_count;
static int held_key_counts[256];
static bool key_down[256];
static int draw_calls_without_cairo;
static int main_draw_calls;
static int popup_draw_calls;
static int buffer_release_calls;
static int release_before_buffer_free;
static int display_flushes;
static int flushed_vkbd_events;
static int surface_ops_after_close;

static void zwp_virtual_keyboard_v1_key(struct zwp_virtual_keyboard_v1 *vkbd,
                                        uint32_t time, uint32_t key,
                                        enum wl_keyboard_key_state state)
{
    (void)vkbd;
    assert(vkbd_event_count < 64);
    vkbd_events[vkbd_event_count++] = (struct vkbd_event){time, key, state};
    if (key < 256) {
        if (state == WL_KEYBOARD_KEY_STATE_PRESSED) {
            held_key_counts[key]++;
            key_down[key] = true;
        } else {
            held_key_counts[key]--;
            key_down[key] = false;
        }
    }
    if (state == WL_KEYBOARD_KEY_STATE_RELEASED && buffer_release_calls == 0)
        release_before_buffer_free++;
}

static void zwp_virtual_keyboard_v1_modifiers(struct zwp_virtual_keyboard_v1 *vkbd,
                                              uint32_t depressed, uint32_t latched,
                                              uint32_t locked, uint32_t group)
{
    (void)vkbd; (void)latched; (void)locked; (void)group;
    last_mods_sent = depressed;
    mods_sent_count++;
}

/* Mock surfaces, buffers, and Wayland objects */
static int dummy_cairo_main, dummy_cairo_popup;
static struct clr_scheme test_schemes[2];
static struct drwbuf draw_back_buf, popup_back_buf;
static struct wl_surface dummy_main_surf, dummy_popup_surf;
static struct drwsurf draw_surf, popup_draw_surf;
static struct zwlr_layer_surface_v1 dummy_layer_surface;
static struct zwlr_layer_surface_v1 *layer_surface;
static struct wp_fractional_scale_v1 *wfs_draw_surf;
static struct wp_viewport *draw_surf_viewport, *popup_draw_surf_viewport;
static struct xdg_popup *popup_xdg_popup;
static struct xdg_surface *popup_xdg_surface;
static struct wl_display dummy_display;
static struct wl_display *display = &dummy_display;
static struct wl_pointer dummy_pointer;
static struct wl_touch dummy_touch;
static struct wl_pointer *pointer;
static struct wl_touch *touch;
static struct wl_pointer_listener pointer_listener;
static struct wl_touch_listener touch_listener;
static struct zwp_virtual_keyboard_v1 dummy_vkbd;
static struct kbd keyboard;
static bool layer_surface_configured = true;
static bool popup_xdg_surface_configured = true;
static bool hidden, cur_press, run_display = true;
static int cur_x, cur_y;
static uint32_t height = 270;

static struct key key_m = { .label = "m", .shift_label = "M", .type = Code, .code = KEY_M, .x = 0, .y = 0, .w = 100, .h = 100 };
static struct key key_e = { .label = "e", .shift_label = "E", .type = Code, .code = KEY_E, .x = 100, .y = 0, .w = 100, .h = 100 };
static struct key key_at = { .label = "@", .shift_label = "@", .type = Code, .code = KEY_2, .code_mod = Shift, .x = 200, .y = 0, .w = 100, .h = 100 };
static struct key key_shift = { .label = "Shift", .shift_label = "Shift", .type = Mod, .code = Shift, .x = 300, .y = 0, .w = 100, .h = 100 };
static struct key key_copy = { .label = "e", .shift_label = "E", .type = Copy, .code = 0x00e9, .code_mod = 0x00c9, .x = 400, .y = 0, .w = 100, .h = 100 };
static struct key key_backspace = { .label = "BS", .shift_label = "BS", .type = Code, .code = KEY_BACKSPACE, .x = 500, .y = 0, .w = 100, .h = 100 };
static struct key key_ctrl = { .label = "Ctrl", .shift_label = "Ctrl", .type = Mod, .code = Ctrl, .x = 600, .y = 0, .w = 100, .h = 100 };

static int64_t fake_now = 1000;
#define monotonic_ms wvkbd_unused_monotonic_ms
#define itimerspec test_itimerspec
#define read test_read
struct test_itimerspec { struct { long tv_sec, tv_nsec; } it_interval, it_value; };
static int timerfd_settime(int fd, int flags, const struct itimerspec *val, void *old) {
    (void)fd; (void)flags; (void)val; (void)old; return 0;
}
static long test_read(int fd, void *buf, unsigned long sz) {
    (void)fd; (void)buf; (void)sz; return 8;
}
#define CLOCK_MONOTONIC 1
struct timespec { long tv_sec; long tv_nsec; };
static int clock_gettime(int clk, struct timespec *t) {
    (void)clk;
    t->tv_sec = fake_now / 1000;
    t->tv_nsec = (fake_now % 1000) * 1000000L;
    return 0;
}
#undef monotonic_ms

static void record_draw_target(struct drwsurf *ds) {
    if (!ds || !ds->surf || !ds->back_buffer || !ds->back_buffer->cairo) {
        draw_calls_without_cairo++;
        return;
    }
    if (ds == &draw_surf)
        main_draw_calls++;
    else if (ds == &popup_draw_surf)
        popup_draw_calls++;
}
static void drw_do_clear(struct drwsurf *ds, uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    (void)x; (void)y; (void)w; (void)h;
    record_draw_target(ds);
}
static void drw_fill_rectangle(struct drwsurf *ds, uint32_t col, uint32_t x, uint32_t y,
                               uint32_t w, uint32_t h, int rounding) {
    (void)col; (void)x; (void)y; (void)w; (void)h; (void)rounding;
    record_draw_target(ds);
}
static void draw_inset(struct drwsurf *ds, uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                       uint32_t border, uint32_t col, int rounding) {
    (void)x; (void)y; (void)w; (void)h; (void)border; (void)col; (void)rounding;
    record_draw_target(ds);
}
static void draw_over_inset(struct drwsurf *ds, uint32_t x, uint32_t y, uint32_t w, uint32_t h,
                            uint32_t border, uint32_t col, int rounding) {
    (void)x; (void)y; (void)w; (void)h; (void)border; (void)col; (void)rounding;
    record_draw_target(ds);
}
static void drw_draw_text(struct drwsurf *ds, uint32_t col, uint32_t x, uint32_t y,
                          uint32_t w, uint32_t h, uint32_t border, const char *label, void *font) {
    (void)col; (void)x; (void)y; (void)w; (void)h; (void)border; (void)label; (void)font;
    record_draw_target(ds);
}
static void drwsurf_release_buffers(struct drwsurf *ds) {
    buffer_release_calls++;
    if (ds->back_buffer) ds->back_buffer->cairo = NULL;
    ds->attached = false;
}
static void kbd_draw_layout(struct kbd *kb) {
    record_draw_target(kb->surf);
}
static void kbd_switch_layout(struct kbd *kb, struct layout *l, size_t idx) {
    (void)l; (void)idx;
    kbd_draw_layout(kb);
}
static void kbd_next_layer(struct kbd *kb, struct key *k, bool invert) {
    (void)kb; (void)k; (void)invert;
}
static struct key *kbd_get_key(struct kbd *kb, int x, int y) {
    (void)kb;
    if (y < 0 || y >= 100) return NULL;
    if (x >= 0 && x < 100) return &key_m;
    if (x >= 100 && x < 200) return &key_e;
    if (x >= 200 && x < 300) return &key_at;
    if (x >= 300 && x < 400) return &key_shift;
    if (x >= 400 && x < 500) return &key_copy;
    if (x >= 500 && x < 600) return &key_backspace;
    if (x >= 600 && x < 700) return &key_ctrl;
    return NULL;
}
void kbd_clear_last_popup(struct kbd *kb);
void kbd_draw_key(struct kbd *kb, struct key *k, enum key_draw_type type);
void kbd_unpress_key(struct kbd *kb, uint32_t time);
void kbd_release_key_keep_popup(struct kbd *kb, uint32_t time);
void kbd_release_key(struct kbd *kb, uint32_t time);
void zwp_virtual_keyboard_v1_key_mods(struct zwp_virtual_keyboard_v1 *vkbd, uint32_t time, uint32_t mods, enum wl_keyboard_key_state state);

static void kbd_press_key(struct kbd *kb, struct key *k, uint32_t time) {
    if (k->type == Code) {
        if (k->code_mod) {
            zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, k->code_mod, WL_KEYBOARD_KEY_STATE_PRESSED);
            if (k->reset_mod)
                zwp_virtual_keyboard_v1_modifiers(kb->vkbd, k->code_mod, 0, 0, 0);
            else
                zwp_virtual_keyboard_v1_modifiers(kb->vkbd, kb->mods ^ k->code_mod, 0, 0, 0);
        } else {
            zwp_virtual_keyboard_v1_modifiers(kb->vkbd, kb->mods, 0, 0, 0);
        }
        kb->last_swipe = kb->last_press = k;
        kbd_draw_key(kb, k, Press);
        zwp_virtual_keyboard_v1_key(kb->vkbd, time, k->code, WL_KEYBOARD_KEY_STATE_PRESSED);
    } else if (k->type == Mod) {
        kb->mods ^= k->code;
        zwp_virtual_keyboard_v1_key_mods(kb->vkbd, time, k->code,
            (kb->mods & k->code) ? WL_KEYBOARD_KEY_STATE_PRESSED : WL_KEYBOARD_KEY_STATE_RELEASED);
        zwp_virtual_keyboard_v1_modifiers(kb->vkbd, kb->mods, 0, 0, 0);
    } else if (k->type == Copy) {
        kb->last_swipe = kb->last_press = k;
        kbd_draw_key(kb, k, Press);
        zwp_virtual_keyboard_v1_modifiers(kb->vkbd, kb->mods, 0, 0, 0);
        zwp_virtual_keyboard_v1_key(kb->vkbd, time, 127, WL_KEYBOARD_KEY_STATE_PRESSED);
    }
}
static void kbd_motion_key(struct kbd *kb, uint32_t time, uint32_t x, uint32_t y) {
    (void)x; (void)y;
    kbd_unpress_key(kb, time);
    kbd_clear_last_popup(kb);
}

static void zwlr_layer_surface_v1_set_margin(struct zwlr_layer_surface_v1 *s, int t, int r, int b, int l) {
    (void)t; (void)r; (void)b; (void)l;
    if (!s || !run_display) surface_ops_after_close++;
}
static void zwlr_layer_surface_v1_set_exclusive_zone(struct zwlr_layer_surface_v1 *s, int z) {
    (void)z;
    if (!s || !run_display) surface_ops_after_close++;
}
static void zwlr_layer_surface_v1_destroy(struct zwlr_layer_surface_v1 *s) { (void)s; }
static void wl_surface_commit(struct wl_surface *s) {
    if (!s || !run_display) surface_ops_after_close++;
}
static void wl_surface_destroy(struct wl_surface *s) { (void)s; }
static void wl_callback_destroy(struct wl_callback *c) { (void)c; }
static void wp_fractional_scale_v1_destroy(struct wp_fractional_scale_v1 *p) { (void)p; }
static void wp_viewport_destroy(struct wp_viewport *p) { (void)p; }
static void xdg_popup_destroy(struct xdg_popup *p) { (void)p; }
static void xdg_surface_destroy(struct xdg_surface *p) { (void)p; }
static struct wl_pointer *wl_seat_get_pointer(struct wl_seat *s) { (void)s; return &dummy_pointer; }
static struct wl_touch *wl_seat_get_touch(struct wl_seat *s) { (void)s; return &dummy_touch; }
static void wl_pointer_add_listener(struct wl_pointer *p, const struct wl_pointer_listener *l, void *d) { (void)p; (void)l; (void)d; }
static void wl_touch_add_listener(struct wl_touch *t, const struct wl_touch_listener *l, void *d) { (void)t; (void)l; (void)d; }
static void wl_pointer_destroy(struct wl_pointer *p) { (void)p; }
static void wl_touch_destroy(struct wl_touch *t) { (void)t; }
static int wl_display_flush(struct wl_display *d) {
    (void)d;
    display_flushes++;
    flushed_vkbd_events = vkbd_event_count;
    return 0;
}
static void report_visibility(bool v) { (void)v; }
static void show(void) {}
static void toggle_visibility(void) {}
static void pipewarn(void) {}
void hide(void);

static int queued_cancel_on_dispatch;
static int queued_close_on_dispatch;
static int poll_advance_ms = 305;
static int last_poll_timeout;
static void orchard_poll(struct pollfd *fds, unsigned long count, int timeout) {
    (void)fds; (void)count;
    last_poll_timeout = timeout;
    fake_now += poll_advance_ms;
}
void wl_touch_cancel(void *data, struct wl_touch *wl_touch);
void layer_surface_closed(void *data, struct zwlr_layer_surface_v1 *surface);
static int wl_display_dispatch_pending(struct wl_display *d) {
    (void)d;
    if (queued_cancel_on_dispatch) {
        queued_cancel_on_dispatch = 0;
        wl_touch_cancel(NULL, NULL);
    }
    if (queued_close_on_dispatch) {
        queued_close_on_dispatch = 0;
        layer_surface_closed(NULL, layer_surface);
    }
    return 0;
}
'''


TEST_RUNNER = r'''
static void run_one_loop_iteration(void)
{
    struct pollfd fds[3] = {0};
    int WAYLAND_FD = 0, SIGNAL_FD = 1, LINGER_FD = 2;
    (void)WAYLAND_FD; (void)SIGNAL_FD; (void)LINGER_FD;
    run_display = true;
    /* Execute exactly one iteration of main.c's patched event loop. */
__MAIN_LOOP_BODY__
}

static void reset_state(void)
{
    memset(vkbd_events, 0, sizeof(vkbd_events));
    vkbd_event_count = 0;
    memset(held_key_counts, 0, sizeof(held_key_counts));
    memset(key_down, 0, sizeof(key_down));
    last_mods_sent = 0;
    mods_sent_count = 0;
    draw_calls_without_cairo = 0;
    main_draw_calls = 0;
    popup_draw_calls = 0;
    buffer_release_calls = 0;
    release_before_buffer_free = 0;
    display_flushes = 0;
    flushed_vkbd_events = 0;
    surface_ops_after_close = 0;
    queued_cancel_on_dispatch = 0;
    queued_close_on_dispatch = 0;
    poll_advance_ms = 305;
    last_poll_timeout = -999;
    fake_now = 1000;

    draw_back_buf.cairo = &dummy_cairo_main;
    popup_back_buf.cairo = &dummy_cairo_popup;
    draw_surf = (struct drwsurf){ .surf = &dummy_main_surf, .back_buffer = &draw_back_buf };
    popup_draw_surf = (struct drwsurf){ .surf = &dummy_popup_surf, .back_buffer = &popup_back_buf };
    layer_surface = &dummy_layer_surface;
    layer_surface_configured = true;
    popup_xdg_surface_configured = true;
    hidden = false;
    cur_press = false;
    run_display = true;
    cur_x = cur_y = 50;
    pointer = &dummy_pointer;
    touch = &dummy_touch;

    keyboard = (struct kbd){
        .show_popup = true,
        .exclusive = true,
        .h = 270,
        .schemes = test_schemes,
        .surf = &draw_surf,
        .popup_surf = &popup_draw_surf,
        .vkbd = &dummy_vkbd,
    };
    drag_source = DRAG_NONE;
    pending_source = DRAG_NONE;
    held_source = DRAG_NONE;
    pending_preview_visible = false;
    animating = false;
    animation_hide = false;
    popup_linger_fd = 3;
    popup_lingering = false;
    (void)resize_show;
    /* Release any held state via public callbacks if needed */
}

static int count_events(uint32_t code, enum wl_keyboard_key_state state)
{
    int n = 0;
    for (int i = 0; i < vkbd_event_count; i++)
        if (vkbd_events[i].code == code && vkbd_events[i].state == state)
            n++;
    return n;
}

static void assert_no_keys_stuck(void)
{
    assert(keyboard.last_press == NULL);
    for (int i = 0; i < 256; i++)
        assert(held_key_counts[i] == 0);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    const char *name = argv[1];
    reset_state();

    if (!strcmp(name, "quick_pointer_click")) {
        cur_x = 50; cur_y = 50;
        wl_pointer_button(NULL, NULL, 1, 1000, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
        wl_pointer_button(NULL, NULL, 2, 1040, BTN_LEFT, WL_POINTER_BUTTON_STATE_RELEASED);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(vkbd_events[0].state == WL_KEYBOARD_KEY_STATE_PRESSED);
        assert(vkbd_events[1].state == WL_KEYBOARD_KEY_STATE_RELEASED);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "held_pointer_leave")) {
        cur_x = 50; cur_y = 50;
        wl_pointer_button(NULL, NULL, 1, 1000, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
        pending_commit();
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        wl_pointer_leave(NULL, NULL, 2, &dummy_main_surf);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(!cur_press && cur_x == -1 && cur_y == -1);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "multitouch_rollover")) {
        /* Finger A presses m and commits via >=12 px sideways jitter. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 20 * 256, 50 * 256);
        wl_touch_motion(NULL, NULL, 1020, 10, 40 * 256, 50 * 256);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        /* Finger B touches down on e before finger A lifts. */
        wl_touch_down(NULL, NULL, 2, 1030, &dummy_main_surf, 11, 150 * 256, 50 * 256);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        /* Finger A lifts, then finger B lifts. */
        wl_touch_up(NULL, NULL, 3, 1040, 10);
        wl_touch_up(NULL, NULL, 4, 1050, 11);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_E, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_E, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "unrelated_finger_motion")) {
        /* Touch A holds m; touch B moves off the key without cancelling A. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        wl_touch_motion(NULL, NULL, 1100, 99, 250 * 256, 50 * 256);
        assert(keyboard.last_press == &key_m);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        wl_touch_up(NULL, NULL, 2, 1200, 99);
        assert(keyboard.last_press == &key_m);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        wl_touch_up(NULL, NULL, 3, 1300, 10);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "touch_up_during_anim_or_unconfigured")) {
        /* Case 1: animating = true while m is held. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        animating = true;
        wl_touch_up(NULL, NULL, 2, 1100, 10);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();

        /* Case 2: surface unconfigured and buffers gone while m is held. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        layer_surface_configured = false;
        draw_back_buf.cairo = NULL;
        popup_back_buf.cairo = NULL;
        wl_touch_up(NULL, NULL, 2, 1100, 10);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "hide_and_close_during_held_key")) {
        /* Direct hide() (rotation / resize / relayout). */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        hide();
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(release_before_buffer_free == 1);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();

        /* layer_surface_closed() during held key. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        layer_surface_closed(NULL, layer_surface);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "touch_cancel_under_drag_or_unconfigured")) {
        /* Held key while drag_source == DRAG_TOUCH. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        drag_source = DRAG_TOUCH;
        fake_now = 2500;
        wl_touch_cancel(NULL, NULL);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(vkbd_events[1].time == 2500);
        assert_no_keys_stuck();

        /* Held key while !layer_surface_configured and buffers released. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        layer_surface_configured = false;
        draw_back_buf.cairo = NULL;
        popup_back_buf.cairo = NULL;
        fake_now = 3200;
        wl_touch_cancel(NULL, NULL);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(vkbd_events[1].time == 3200);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "seat_capability_drop")) {
        /* Touch capability lost while touch holds m. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        seat_handle_capabilities(NULL, NULL, WL_SEAT_CAPABILITY_POINTER);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(touch == NULL);
        assert_no_keys_stuck();

        /* Pointer capability lost while pointer holds m. */
        reset_state();
        cur_x = 50; cur_y = 50;
        wl_pointer_button(NULL, NULL, 1, 1000, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
        pending_commit();
        seat_handle_capabilities(NULL, NULL, WL_SEAT_CAPABILITY_TOUCH);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(pointer == NULL && !cur_press);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "main_loop_dispatch_before_deadline")) {
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        queued_cancel_on_dispatch = 1;
        run_one_loop_iteration();
        assert(vkbd_event_count == 0);
        assert(pending_source == DRAG_NONE);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "forced_code_mod_and_null_draw_buffers")) {
        /* Configured press+release of '@' (.code_mod = Shift) with kb->mods == 0. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 250 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1040, 10);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(last_mods_sent == 0);
        assert_no_keys_stuck();

        /* Release after draw buffers are freed must still emit RELEASED with zero NULL Cairo draws. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 250 * 256, 50 * 256);
        pending_commit();
        draw_back_buf.cairo = NULL;
        popup_back_buf.cairo = NULL;
        layer_surface_configured = false;
        wl_touch_up(NULL, NULL, 2, 1100, 10);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(last_mods_sent == 0);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();

        /* Copy key's code_mod holds a shifted Unicode codepoint, not modifier bits. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 450 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1040, 10);
        assert(count_events(127, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(127, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        assert(count_events(KEY_LEFTALT, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "queued_layer_close_at_hold_deadline")) {
        /* Pending press when layer_surface_closed arrives at the 300 ms deadline:
         * no overdue press may be committed, and display must be flushed. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        queued_close_on_dispatch = 1;
        poll_advance_ms = 305;
        run_one_loop_iteration();
        assert(!run_display);
        assert(vkbd_event_count == 0);
        assert(pending_source == DRAG_NONE);
        assert(display_flushes >= 1);
        assert(surface_ops_after_close == 0);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();

        /* Held key + active animation when layer_surface_closed arrives:
         * animation ticks must be skipped and the queued RELEASED event flushed. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        animating = true;
        animation_from = 0;
        animation_to = 270;
        animation_hide = true;
        animation_started = fake_now;
        queued_close_on_dispatch = 1;
        poll_advance_ms = 50;
        run_one_loop_iteration();
        assert(!run_display);
        assert(!animating);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(display_flushes >= 1);
        assert(flushed_vkbd_events == vkbd_event_count);
        assert(surface_ops_after_close == 0);
        assert(draw_calls_without_cairo == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "mixed_source_touch_cancel")) {
        /* Pointer holds Backspace; unrelated wl_touch_cancel must leave it held. */
        cur_x = 550; cur_y = 50;
        wl_pointer_button(NULL, NULL, 1, 1000, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
        pending_commit();
        assert(keyboard.last_press == &key_backspace);
        assert(held_source == DRAG_POINTER);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);

        wl_touch_cancel(NULL, NULL);
        assert(keyboard.last_press == &key_backspace);
        assert(held_source == DRAG_POINTER);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);

        wl_pointer_button(NULL, NULL, 2, 1400, BTN_LEFT, WL_POINTER_BUTTON_STATE_RELEASED);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "overlapping_latched_and_forced_shift")) {
        /* Latched Shift + forced code_mod=Shift ('@'): per wvkbd one-shot Shift
         * semantics, releasing '@' unlatches Shift once (no double release) and
         * leaves no modifier or key stuck down. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 350 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1030, 10);
        assert(keyboard.mods == Shift);
        wl_touch_down(NULL, NULL, 3, 1100, &dummy_main_surf, 11, 250 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 4, 1140, 11);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(keyboard.mods == 0);
        assert(last_mods_sent == 0);
        assert(!key_down[KEY_2] && !key_down[KEY_LEFTSHIFT]);
        assert(keyboard.last_press == NULL);

        /* CapsLock active + forced code_mod=Shift ('@'): forced Shift releases
         * cleanly while locked CapsLock is preserved. */
        reset_state();
        keyboard.mods = CapsLock;
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 250 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1040, 10);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(keyboard.mods == CapsLock);
        assert(last_mods_sent == CapsLock);
        assert_no_keys_stuck();

        /* Latched Ctrl + forced code_mod=Shift ('@'): both unlatch/release once. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 650 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1030, 10);
        assert(keyboard.mods == Ctrl);
        wl_touch_down(NULL, NULL, 3, 1100, &dummy_main_surf, 11, 250 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 4, 1140, 11);
        assert(count_events(KEY_2, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTCTRL, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(count_events(KEY_LEFTSHIFT, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert(keyboard.mods == 0);
        assert(last_mods_sent == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "missing_popup_buffer_with_valid_main")) {
        /* Main buffer valid, popup buffer missing: real kbd_draw_key must draw
         * on main without touching popup_surf or crashing. */
        popup_back_buf.cairo = NULL;
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        wl_touch_up(NULL, NULL, 2, 1040, 10);
        assert(draw_calls_without_cairo == 0);
        assert(main_draw_calls > 0);
        assert(popup_draw_calls == 0);
        assert(keyboard.last_popup_w == 0 && keyboard.last_popup_h == 0);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);
        assert(count_events(KEY_M, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();

        /* Popup drawn while valid, then popup buffer disappears before release:
         * kbd_draw_key and kbd_clear_last_popup must skip popup Cairo cleanly. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 50 * 256, 50 * 256);
        pending_commit();
        assert(popup_draw_calls > 0 && keyboard.last_popup_w > 0);
        popup_back_buf.cairo = NULL;
        int popup_draws_before = popup_draw_calls;
        wl_touch_up(NULL, NULL, 2, 1400, 10);
        popup_linger_expired();
        assert(draw_calls_without_cairo == 0);
        assert(popup_draw_calls == popup_draws_before);
        assert(keyboard.last_popup_w == 0 && keyboard.last_popup_h == 0);
        assert_no_keys_stuck();
    } else if (!strcmp(name, "held_key_persists_indefinitely")) {
        /* Subcase 1: Touch-held Backspace sleeps with poll timeout -1 and
         * stays held across long motionless intervals until wl_touch_up. */
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 550 * 256, 50 * 256);
        fake_now = 1300;
        pending_commit();
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_PRESSED) == 1);

        poll_advance_ms = 60000;
        run_one_loop_iteration();
        assert(last_poll_timeout == -1);
        assert(keyboard.last_press == &key_backspace);
        assert(held_source == DRAG_TOUCH);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);

        /* Subtle resting-finger jitter inside Backspace and another long span. */
        wl_touch_motion(NULL, NULL, (uint32_t)fake_now, 10, 552 * 256, 51 * 256);
        run_one_loop_iteration();
        assert(last_poll_timeout == -1);
        assert(keyboard.last_press == &key_backspace);
        assert(held_source == DRAG_TOUCH);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);

        wl_touch_up(NULL, NULL, 2, (uint32_t)fake_now + 50, 10);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();

        /* Subcase 2: Touch-held key stays held across long motionless spans
         * until explicitly cancelled or hidden. */
        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 550 * 256, 50 * 256);
        fake_now = 1300;
        pending_commit();
        poll_advance_ms = 60000;
        run_one_loop_iteration();
        assert(last_poll_timeout == -1);
        assert(keyboard.last_press == &key_backspace);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        wl_touch_cancel(NULL, NULL);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();

        reset_state();
        wl_touch_down(NULL, NULL, 1, 1000, &dummy_main_surf, 10, 550 * 256, 50 * 256);
        fake_now = 1300;
        pending_commit();
        poll_advance_ms = 60000;
        run_one_loop_iteration();
        assert(last_poll_timeout == -1);
        assert(keyboard.last_press == &key_backspace);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        hide();
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();

        /* Subcase 3: Pointer-held key also sleeps with poll timeout -1 and
         * stays held indefinitely until explicitly released. */
        reset_state();
        cur_x = 550; cur_y = 50;
        wl_pointer_button(NULL, NULL, 1, 1000, BTN_LEFT, WL_POINTER_BUTTON_STATE_PRESSED);
        fake_now = 1300;
        pending_commit();
        poll_advance_ms = 60000;
        run_one_loop_iteration();
        assert(last_poll_timeout == -1);
        assert(keyboard.last_press == &key_backspace);
        assert(held_source == DRAG_POINTER);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 0);
        wl_pointer_button(NULL, NULL, 2, (uint32_t)fake_now + 50, BTN_LEFT, WL_POINTER_BUTTON_STATE_RELEASED);
        assert(count_events(KEY_BACKSPACE, WL_KEYBOARD_KEY_STATE_RELEASED) == 1);
        assert_no_keys_stuck();
    } else {
        fprintf(stderr, "Unknown case: %s\n", name);
        return 2;
    }
    return 0;
}
'''


def build_test_source():
    patch_text = PATCH.read_text(encoding='utf-8')
    main_hunks = parse_file_hunks(patch_text, 'main.c')
    kbd_hunks = parse_file_hunks(patch_text, 'keyboard.c')

    gesture_block = extract_gesture_block(main_hunks)
    callbacks = apply_hunks_to_slice(*UPSTREAM_MAIN_CALLBACKS, main_hunks)
    layer_closed = apply_hunks_to_slice(*UPSTREAM_LAYER_CLOSED, main_hunks)
    hide_fn = apply_hunks_to_slice(*UPSTREAM_HIDE, main_hunks)
    main_loop = apply_hunks_to_slice(*UPSTREAM_MAIN_LOOP, main_hunks)
    assert 'while (run_display)' in main_loop
    assert 'wl_display_flush(display);' in main_loop
    main_loop_once = main_loop.replace(
        'while (run_display)',
        'for (int _iter = 0; run_display && _iter < 1; _iter++)',
        1,
    )
    kbd_release = apply_hunks_to_slice(*UPSTREAM_KBD_RELEASE, kbd_hunks)
    kbd_draw = apply_hunks_to_slice(*UPSTREAM_KBD_DRAW, kbd_hunks)

    runner = TEST_RUNNER.replace('__MAIN_LOOP_BODY__', main_loop_once)
    return '\n\n'.join([
        HARNESS_PREFIX,
        kbd_draw,
        kbd_release,
        gesture_block,
        callbacks,
        layer_closed,
        hide_fn,
        runner,
    ])


@unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
class WvkbdKeyReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='wvkbd-key-release-')
        root = Path(cls._tmp.name)
        src = root / 'test.c'
        cls._bin = root / 'test'
        src.write_text(build_test_source(), encoding='utf-8')
        result = subprocess.run(
            ['cc', '-std=c99', '-Wall', '-Wextra', '-Werror',
             '-Wno-unused-parameter', '-Wno-unused-function',
             str(src), '-o', str(cls._bin)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise AssertionError(f'Failed to compile test harness:\n{result.stderr}')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run_case(self, name):
        result = subprocess.run([str(self._bin), name], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_upstream_slices_match_wvkbd_source_when_provided(self):
        source = os.environ.get('WVKBD_SOURCE')
        if not source:
            self.skipTest('set WVKBD_SOURCE to verify upstream slices against wvkbd v0.20')
        main_lines = (Path(source) / 'main.c').read_text(encoding='utf-8').splitlines()
        kbd_lines = (Path(source) / 'keyboard.c').read_text(encoding='utf-8').splitlines()
        for start, snippet in (UPSTREAM_MAIN_CALLBACKS, UPSTREAM_LAYER_CLOSED,
                               UPSTREAM_HIDE, UPSTREAM_MAIN_LOOP):
            expected = snippet.splitlines()
            self.assertEqual(main_lines[start - 1:start - 1 + len(expected)], expected)
        for start, snippet in (UPSTREAM_KBD_RELEASE, UPSTREAM_KBD_DRAW):
            expected = snippet.splitlines()
            self.assertEqual(kbd_lines[start - 1:start - 1 + len(expected)], expected)

    def test_01_quick_pointer_click_releases_key(self):
        self._run_case('quick_pointer_click')

    def test_02_held_pointer_leave_releases_key(self):
        self._run_case('held_pointer_leave')

    def test_03_multitouch_rollover_releases_first_key(self):
        self._run_case('multitouch_rollover')

    def test_04_unrelated_finger_motion_preserves_held_key(self):
        self._run_case('unrelated_finger_motion')

    def test_05_touch_up_during_animation_or_unconfigured_releases_key(self):
        self._run_case('touch_up_during_anim_or_unconfigured')

    def test_06_hide_and_close_during_held_key_release_before_buffer_free(self):
        self._run_case('hide_and_close_during_held_key')

    def test_07_touch_cancel_during_drag_or_unconfigured_uses_monotonic_time(self):
        self._run_case('touch_cancel_under_drag_or_unconfigured')

    def test_08_seat_capability_drop_releases_held_key(self):
        self._run_case('seat_capability_drop')

    def test_09_main_loop_dispatches_pending_before_hold_deadline(self):
        self._run_case('main_loop_dispatch_before_deadline')

    def test_10_forced_code_mod_releases_shift_and_guards_null_draw_buffers(self):
        self._run_case('forced_code_mod_and_null_draw_buffers')

    def test_11_queued_layer_close_at_hold_deadline_skips_commit_and_flushes_release(self):
        self._run_case('queued_layer_close_at_hold_deadline')

    def test_12_mixed_source_touch_cancel_preserves_pointer_held_key(self):
        self._run_case('mixed_source_touch_cancel')

    def test_13_overlapping_latched_and_forced_shift(self):
        self._run_case('overlapping_latched_and_forced_shift')

    def test_14_missing_popup_buffer_with_valid_main_buffer(self):
        self._run_case('missing_popup_buffer_with_valid_main')

    def test_15_held_keys_stay_held_indefinitely_until_released(self):
        self._run_case('held_key_persists_indefinitely')


if __name__ == '__main__':
    unittest.main()
