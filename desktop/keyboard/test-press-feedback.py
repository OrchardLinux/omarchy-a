#!/usr/bin/env python3
"""Compile the actual gesture callbacks against event/drawing spies, no Wayland.

Usage: test-press-feedback.py /path/to/patched/wvkbd/main.c
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def function(source, name):
    # These small C callbacks contain no string/comment brace literals.
    match = re.search(r"\b" + re.escape(name) + r"\([^;{}]*\)\s*\{", source)
    assert match, name
    start = match.start()
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
        end += 1
    return "static void " + source[start:end]


PREFIX = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>

enum drag_source { DRAG_NONE, DRAG_POINTER, DRAG_TOUCH };
enum { Press = 1 };
enum { BTN_LEFT = 0x110, WL_POINTER_BUTTON_STATE_PRESSED = 1 };
struct wl_touch { int unused; };
struct wl_pointer { int unused; };
struct wl_surface { int unused; };
struct key { int unused; };
struct kbd {
    bool show_popup;
    int mods, compose, last_abc_index;
    void *prevlayout;
    struct key *last_press;
    uint32_t last_popup_w; /* a bubble is up */
};
static struct kbd keyboard;
static struct key test_key;
static enum drag_source pending_source, drag_source, held_source;
static int32_t pending_id, drag_touch_id, held_id;
static int pending_x, pending_y, cur_x, cur_y;
static uint32_t pending_time, drag_last_time;
static int64_t pending_started;
static bool pending_preview_visible;
static bool layer_surface_configured = true, popup_xdg_surface_configured = true;
static int pressed, released, draws, redraws, moved, dragged, finished;
/* The bubble's one-shot timer: armed_ms is 0 while disarmed. */
#define itimerspec test_itimerspec
#define read test_read
struct test_itimerspec { struct { long tv_sec, tv_nsec; } it_interval, it_value; };
static int popup_linger_fd = 3, popup_clears;
static bool popup_lingering, test_key_has_bubble = true;
static long armed_ms;
static int timerfd_settime(int fd, int flags, const struct itimerspec *value, void *old) {
    (void)flags; (void)old; assert(fd == 3);
    armed_ms = value->it_value.tv_sec * 1000 + value->it_value.tv_nsec / 1000000;
    return 0;
}
static long test_read(int fd, void *buffer, unsigned long size) {
    (void)buffer; (void)size; assert(fd == 3); return 8;
}
static uint32_t emitted_time;
static int64_t monotonic_ms(void) { return 100; }
static struct key *kbd_get_key(struct kbd *kb, int x, int y) {
    (void)kb;
    return x >= 0 && x < 100 && y >= 0 && y < 100 ? &test_key : NULL;
}
static void kbd_draw_key(struct kbd *kb, struct key *key, int type) {
    assert(key == &test_key && type == Press);
    assert(kb->show_popup); /* the key bubble shows from the first touch */
    if (test_key_has_bubble) kb->last_popup_w = 1; /* keyboard.c: character keys only */
    draws++;
}
static void kbd_clear_last_popup(struct kbd *kb) {
    if (kb->last_popup_w) popup_clears++;
    kb->last_popup_w = 0;
}
static void kbd_draw_layout(struct kbd *kb) { (void)kb; redraws++; }
static void kbd_unpress_key(struct kbd *kb, uint32_t time) { (void)kb; (void)time; }
static void kbd_press_key(struct kbd *kb, struct key *key, uint32_t time) {
    assert(key == &test_key); kb->last_press = key; pressed++; emitted_time = time;
}
static void kbd_release_key_keep_popup(struct kbd *kb, uint32_t time) {
    (void)time; kb->last_press = NULL; released++;
}
static void kbd_release_key(struct kbd *kb, uint32_t time) {
    kbd_release_key_keep_popup(kb, time); kbd_clear_last_popup(kb);
}
static void kbd_switch_layout(struct kbd *kb, void *layout, int index) {
    (void)kb; (void)layout; (void)index;
}
static void drag_begin(enum drag_source source, int32_t id, int y, uint32_t time) {
    (void)id; (void)y; (void)time;
    assert(!pending_preview_visible && redraws == 1);
    drag_source = source; dragged++;
}
static void drag_motion(int y, uint32_t time) { (void)y; (void)time; }
static void drag_finish(bool cancelled, uint32_t time) { (void)cancelled; (void)time; finished++; }
static void kbd_motion_key(struct kbd *kb, uint32_t time, int x, int y) {
    (void)time; (void)x; (void)y; kb->last_press = NULL; moved++; /* upstream lets go of the key */
}
static void touch_feedback(void) {}
static bool animating, cur_press;
typedef int32_t wl_fixed_t;
static int wl_fixed_to_int(wl_fixed_t value) { return value / 256; }
'''

TESTS = r'''
static void reset(void) {
    keyboard = (struct kbd){.show_popup = true, .mods = 2}; /* Caps already latched */
    pending_source = drag_source = held_source = DRAG_NONE;
    pending_id = drag_touch_id = held_id = 0;
    pending_preview_visible = animating = false;
    pressed = released = draws = redraws = moved = dragged = finished = 0;
    popup_linger_fd = 3;
    popup_lingering = false;
    test_key_has_bubble = true;
    popup_clears = 0;
    armed_ms = 0;
}
int main(void) {
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 1000);
    assert(draws == 1 && pressed == 0 && pending_preview_visible);
    assert(keyboard.show_popup && keyboard.mods == 2);
    pending_motion(22, 23, 1020);
    assert(pressed == 0 && pending_preview_visible);
    wl_touch_up(NULL, NULL, 0, 1050, 8); /* unrelated finger */
    assert(pressed == 0 && pending_preview_visible);
    wl_touch_up(NULL, NULL, 0, 1060, 7);
    assert(pressed == 1 && released == 1 && emitted_time == 1000);
    assert(!pending_preview_visible && pending_source == DRAG_NONE);

    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 2000);
    pending_motion(21, 60, 2020); /* downward swipe, past DRAG_START_DISTANCE */
    assert(dragged == 1 && pressed == 0 && redraws == 1);
    assert(!pending_preview_visible && keyboard.mods == 2);

    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 3000);
    wl_touch_cancel(NULL, NULL);
    assert(redraws == 1 && pressed == 0 && !pending_preview_visible);
    assert(pending_source == DRAG_NONE && keyboard.mods == 2);

    reset();
    pending_begin(DRAG_POINTER, 0, 20, 20, 4000);
    wl_pointer_leave(NULL, NULL, 0, NULL);
    assert(redraws == 1 && pressed == 0 && !pending_preview_visible);
    assert(pending_source == DRAG_NONE && cur_x == -1 && cur_y == -1);

    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 5000);
    pending_commit(); /* long-hold deadline follows this same path */
    pending_commit();
    assert(pressed == 1 && !pending_preview_visible && draws == 1);

    reset();
    pending_begin(DRAG_TOUCH, 7, 200, 200, 6000); /* padding/outside a key */
    assert(draws == 0 && !pending_preview_visible && pressed == 0);
    wl_touch_cancel(NULL, NULL);
    assert(redraws == 0);

    /* A held key stays held while the finger rests on it, so it can repeat:
     * a resting finger jitters. Leaving the key lets go of it. */
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 7000);
    pending_commit(); /* the long-hold deadline */
    wl_touch_motion(NULL, NULL, 7400, 7, 22 * 256, 21 * 256);
    wl_touch_motion(NULL, NULL, 7500, 7, 19 * 256, 20 * 256);
    assert(pressed == 1 && moved == 0 && keyboard.last_press == &test_key);
    wl_touch_motion(NULL, NULL, 7600, 7, 200 * 256, 20 * 256);
    assert(moved == 1 && keyboard.last_press == NULL);
    wl_touch_up(NULL, NULL, 0, 7700, 7);
    assert(pressed == 1 && released == 1);

    /* Sliding sideways within the key before the deadline presses it and
     * keeps it held; sliding off it presses and lets go, as before. */
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 8000);
    pending_motion(40, 20, 8050);
    assert(pressed == 1 && moved == 0 && keyboard.last_press == &test_key);
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 8100);
    pending_motion(200, 20, 8150);
    assert(pressed == 1 && moved == 1);

    /* The mouse pointer follows the same rule. */
    reset();
    cur_press = true;
    pending_begin(DRAG_POINTER, 0, 20, 20, 9000);
    pending_commit();
    wl_pointer_motion(NULL, NULL, 9400, 21 * 256, 22 * 256);
    assert(moved == 0 && keyboard.last_press == &test_key);
    wl_pointer_motion(NULL, NULL, 9500, 200 * 256, 22 * 256);
    assert(moved == 1);

    /* The bubble stays up 150 ms after the finger lifts, on a one-shot timer. */
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 10000);
    wl_touch_up(NULL, NULL, 0, 10040, 7);
    assert(pressed == 1 && released == 1 && keyboard.last_popup_w);
    assert(popup_lingering && armed_ms == 150 && popup_clears == 0);
    popup_linger_expired();
    assert(!keyboard.last_popup_w && !popup_lingering && popup_clears == 1);
    popup_linger_expired(); /* a late wake-up changes nothing */
    assert(popup_clears == 1);

    /* A new press replaces a lingering bubble at once; the old timer, should
     * it still fire, leaves the new one alone. */
    reset();
    pending_begin(DRAG_TOUCH, 7, 20, 20, 11000);
    wl_touch_up(NULL, NULL, 0, 11040, 7);
    assert(popup_lingering);
    test_key_has_bubble = false; /* say Shift: no bubble of its own */
    pending_begin(DRAG_TOUCH, 8, 20, 20, 11080);
    assert(!keyboard.last_popup_w && popup_clears == 1);
    assert(!popup_lingering && armed_ms == 0);
    test_key_has_bubble = true;
    wl_touch_up(NULL, NULL, 0, 11120, 8);
    assert(!popup_lingering && armed_ms == 0); /* no bubble, no timer */
    pending_begin(DRAG_TOUCH, 9, 20, 20, 11200);
    assert(keyboard.last_popup_w);
    popup_linger_expired();
    assert(keyboard.last_popup_w); /* still under the finger */

    /* The mouse pointer's bubble lingers too, and the key is released. */
    reset();
    cur_press = true;
    pending_begin(DRAG_POINTER, 0, 20, 20, 12000);
    cur_press = false;
    wl_pointer_button(NULL, NULL, 0, 12040, BTN_LEFT, 0);
    assert(pressed == 1 && released == 1 && keyboard.last_press == NULL);
    assert(popup_lingering && armed_ms == 150 && keyboard.last_popup_w);

    /* Without a timer the bubble goes when the finger lifts, as before. */
    reset();
    popup_linger_fd = -1;
    pending_begin(DRAG_TOUCH, 7, 20, 20, 13000);
    wl_touch_up(NULL, NULL, 0, 13040, 7);
    assert(!popup_lingering && !keyboard.last_popup_w && popup_clears == 1);

    puts("Key bubbles: linger 150 ms after release, replaced by a new press, one-shot timer only while up OK");
    puts("Held keys: stay held under a resting finger, let go when the finger leaves OK");
    puts("Press feedback: immediate draw, deferred input, tap/hold, swipe, cancel, pointer leave and latched modifiers OK");
}
'''


def main():
    source = Path(sys.argv[1]).read_text()
    functions = "\n\n".join(function(source, name) for name in
                             ("popup_linger_stop", "popup_linger_clear", "popup_linger_expired",
                              "release_held_immediately", "release_key_lingering",
                              "pending_preview_clear", "pending_begin", "pending_commit", "held_motion",
                              "pending_motion", "wl_touch_up", "wl_touch_motion", "wl_touch_cancel",
                              "wl_pointer_leave", "wl_pointer_motion", "wl_pointer_button"))
    # Callback names also appear in forward declarations: select definitions.
    assert "void wl_touch_up(" in functions
    # The gesture distances and the bubble's linger, as main.c sets them.
    constants = re.findall(r"^#define (?:DRAG_START_DISTANCE|POPUP_LINGER_MS) .*$", source, re.M)
    assert len(constants) == 2, constants
    # A hide clears a lingering bubble at once and leaves no timer armed.
    assert "popup_linger_clear();" in function(source, "request_hide")
    assert "popup_linger_stop();" in function(source, "hide")
    compiler = shutil.which("cc")
    if not compiler:
        raise SystemExit("A host C compiler is required")
    with tempfile.TemporaryDirectory(prefix="wvkbd-feedback-") as tmp:
        root = Path(tmp)
        test = root / "test.c"
        test.write_text(PREFIX + "\n".join(constants) + "\n" + functions + TESTS)
        subprocess.run([compiler, "-std=c99", "-Wall", "-Wextra", "-Werror",
                        "-Wno-unused-parameter", "-Wno-unused-function", str(test), "-o", str(root / "test")], check=True)
        subprocess.run([str(root / "test")], check=True)


if __name__ == "__main__":
    main()
