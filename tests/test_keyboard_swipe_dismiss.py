"""The on-screen keyboard puts itself away on a real swipe down, not on a tap.

Compiles the patch's own gesture code (pending_motion, drag_begin, drag_motion,
drag_finish) against stubs and replays touches: a fingertip pressed flatter
onto a key moves its touch point down by up to about 30 px, fast, anywhere on
the keyboard, the bottom row included.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'desktop/keyboard/wvkbd-0.20.patch'


def added_main_c():
    text = PATCH.read_text(encoding='utf-8')
    start = text.index('diff -rU0 a/main.c b/main.c')
    end = text.index('\ndiff -rU0 ', start + 1)
    return '\n'.join(line[1:] for line in text[start:end].splitlines()
                     if line.startswith('+') and not line.startswith('+++'))


def function(source, name):
    match = re.search(r'^static \w+ ' + name + r'\([^;{}]*\)\s*\{', source, re.M)
    assert match, name
    end = source.index('{', match.start()) + 1
    depth = 1
    while depth:
        depth += {'{': 1, '}': -1}.get(source[end], 0)
        end += 1
    return source[match.start():end]


HARNESS = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
enum drag_source { DRAG_NONE, DRAG_POINTER, DRAG_TOUCH };
static enum drag_source drag_source, pending_source;
static int32_t drag_touch_id, pending_id;
static int drag_start_y, drag_offset, drag_last_y, pending_x, pending_y;
static uint32_t drag_last_time, pending_time, height = 300;
static double drag_velocity;
static bool animating, animation_hide;
static int animation_from, animation_to, hides, commits;
static int64_t animation_started;
static int keyboard;
static int64_t monotonic_ms(void) { return 0; }
static void hide(void) { hides++; }
static void drag_position(int offset) {
    if (offset < 0) offset = 0;
    if (offset > (int)height) offset = height;
    drag_offset = offset;
}
static void pending_preview_clear(void) {}
static void kbd_release_key(int *kb, uint32_t t) { (void)kb; (void)t; }
static void pending_commit(void) { pending_source = DRAG_NONE; commits++; }
static void held_motion(int x, int y, uint32_t t) { (void)x; (void)y; (void)t; }
'''

MAIN = r'''
/* Touch down at (x, y), move straight down by dy in ms milliseconds, lift.
 * Returns 1 if the keyboard went away, 0 if it stayed, 2 if it typed. */
static int gesture(int x, int y, int dy, int ms) {
    drag_source = DRAG_NONE; drag_offset = 0; animating = false;
    animation_hide = false; hides = commits = 0;
    pending_source = DRAG_TOUCH; pending_id = 0;
    pending_x = x; pending_y = y; pending_time = 1000;
    int steps = 6;
    for (int i = 1; i <= steps; i++) {
        int ny = y + dy * i / steps;
        uint32_t t = 1000 + (uint32_t)(ms * i / steps);
        if (drag_source == DRAG_TOUCH) drag_motion(ny - drag_offset, t);
        else if (pending_source == DRAG_TOUCH) pending_motion(x, ny, t);
    }
    if (drag_source == DRAG_TOUCH) drag_finish(false, 1000 + (uint32_t)ms);
    else if (pending_source == DRAG_TOUCH) pending_commit();
    if (animation_hide || hides) return 1;
    return commits ? 2 : 0;
}

int main(void) {
    /* A fingertip pressed flatter, fast: still a letter, middle or bottom row. */
    assert(gesture(100, 150, 30, 40) == 2);
    assert(gesture(100, 280, 30, 40) == 2);
    /* A bigger roll on the space bar still never puts the keyboard away. */
    assert(gesture(100, 280, 50, 40) == 0);
    /* A real flick puts it away. */
    assert(gesture(100, 100, 90, 60) == 1);
    /* A slow drag a third of the keyboard down puts it away; a short one not. */
    assert(gesture(100, 60, 110, 900) == 1);
    assert(gesture(100, 60, 60, 900) == 0);
    return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
class KeyboardSwipeDismissTests(unittest.TestCase):
    def test_taps_stay_taps_and_swipes_dismiss(self):
        source = added_main_c()
        defines = '\n'.join(line for line in source.splitlines()
                            if line.startswith('#define DRAG_'))
        self.assertIn('DRAG_START_DISTANCE', defines)
        code = HARNESS + defines + '\n' + '\n'.join(
            function(source, name) for name in
            ('drag_begin', 'drag_motion', 'drag_finish', 'pending_motion')) + MAIN
        with tempfile.TemporaryDirectory(prefix='wvkbd-swipe-') as tmp:
            test = Path(tmp) / 'test.c'
            test.write_text(code, encoding='utf-8')
            subprocess.run(['cc', '-std=c99', '-Wall', '-Wextra', '-Werror',
                            str(test), '-o', str(Path(tmp) / 'test')], check=True)
            subprocess.run([str(Path(tmp) / 'test')], check=True)


if __name__ == '__main__':
    unittest.main()
