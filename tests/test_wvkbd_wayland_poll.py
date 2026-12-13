"""wvkbd's loop never waits on the Wayland socket alone: show and hide are heard.

wl_display_dispatch() polls the display's socket by itself, with no timeout,
when what it read holds nothing to dispatch, and SIGUSR1 and SIGUSR2 reach
wvkbd only through its signalfd. Compiles the patch's own orchard_poll()
against libwayland-client and plays the compositor over a socket pair.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'desktop/keyboard/wvkbd-0.20.patch'


def main_c_section():
    text = PATCH.read_text(encoding='utf-8')
    start = text.index('diff -rU0 a/main.c b/main.c')
    end = text.index('\ndiff -rU0 ', start + 1)
    return text[start:end]


def added_main_c():
    return '\n'.join(line[1:] for line in main_c_section().splitlines()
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


def wayland_flags():
    if not (shutil.which('cc') and shutil.which('pkg-config')):
        return None
    result = subprocess.run(['pkg-config', '--cflags', '--libs', 'wayland-client'],
                            capture_output=True, text=True)
    return result.stdout.split() if result.returncode == 0 else None


HARNESS = r'''
#include <assert.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>
#include <wayland-client.h>
static struct wl_display *display;
/* wvkbd's own die: two statements, so an unbraced `if` around it takes one. */
#define die(...)                                                               \
    fprintf(stderr, __VA_ARGS__);                                              \
    exit(1)
'''

MAIN = r'''
static int fired;
static void done(void *data, struct wl_callback *callback, uint32_t serial)
{ (void)data; (void)callback; (void)serial; fired++; }
static const struct wl_callback_listener listener = { done };

/* The compositor sends wl_callback.done (opcode 0, 12 bytes) to `id`. */
static void send_done(int fd, uint32_t id)
{
    uint32_t event[3] = { id, 12u << 16, 1 };
    assert(write(fd, event, sizeof event) == sizeof event);
}

int main(void)
{
    int wire[2], signals[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, wire) == 0);
    assert(pipe(signals) == 0);
    display = wl_display_connect_to_fd(wire[0]);
    assert(display);
    struct pollfd fds[2] = {
        { .fd = wl_display_get_fd(display), .events = POLLIN },
        { .fd = signals[0], .events = POLLIN },
    };
    /* A hang is the bug: end it. */
    alarm(10);

    /* An event for a callback destroyed meanwhile, and a signal waiting. */
    struct wl_callback *gone = wl_display_sync(display);
    uint32_t gone_id = wl_proxy_get_id((struct wl_proxy *)gone);
    wl_callback_destroy(gone);
    send_done(wire[1], gone_id);
    assert(write(signals[1], "s", 1) == 1);
    orchard_poll(fds, 2, -1);
    assert(fds[1].revents & POLLIN);
    assert(wl_display_dispatch_pending(display) == 0);
    /* Again with only the signal: the socket is quiet, nothing to wait for. */
    orchard_poll(fds, 2, -1);
    assert(fds[1].revents & POLLIN);
    char byte;
    assert(read(signals[0], &byte, 1) == 1);

    /* A live callback's event is read and dispatched as before. */
    struct wl_callback *live = wl_display_sync(display);
    wl_callback_add_listener(live, &listener, NULL);
    send_done(wire[1], wl_proxy_get_id((struct wl_proxy *)live));
    orchard_poll(fds, 2, -1);
    assert(wl_display_dispatch_pending(display) == 1);
    assert(fired == 1);
    wl_callback_destroy(live);

    /* Already queued, not yet dispatched, nothing else coming: handled
     * without waiting for more. */
    struct wl_callback *queued = wl_display_sync(display);
    wl_callback_add_listener(queued, &listener, NULL);
    send_done(wire[1], wl_proxy_get_id((struct wl_proxy *)queued));
    assert(wl_display_prepare_read(display) == 0);
    assert(wl_display_read_events(display) == 0);
    orchard_poll(fds, 2, -1);
    assert(fired == 2);
    wl_callback_destroy(queued);

    /* Part of an event: no waiting for the rest. */
    struct wl_callback *part = wl_display_sync(display);
    uint32_t half = wl_proxy_get_id((struct wl_proxy *)part);
    assert(write(wire[1], &half, sizeof half) == sizeof half);
    assert(write(signals[1], "s", 1) == 1);
    orchard_poll(fds, 2, -1);
    assert(fds[1].revents & POLLIN);
    assert(wl_display_dispatch_pending(display) == 0);
    return 0;
}
'''


class WvkbdWaylandPollTests(unittest.TestCase):
    def test_the_loop_reads_without_dispatching_on_the_socket(self):
        section = main_c_section()
        self.assertIn('-            wl_display_dispatch(display);', section)
        self.assertNotRegex(added_main_c(), r'\bwl_display_dispatch\(display\);')
        self.assertIn('orchard_poll(fds, 3, ', added_main_c())

    @unittest.skipUnless(wayland_flags(), 'needs a C compiler and libwayland-client')
    def test_a_read_with_nothing_to_dispatch_leaves_signals_heard(self):
        code = HARNESS + function(added_main_c(), 'orchard_poll') + MAIN
        with tempfile.TemporaryDirectory(prefix='wvkbd-poll-') as tmp:
            test = Path(tmp) / 'test.c'
            test.write_text(code, encoding='utf-8')
            subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror', str(test),
                            '-o', str(Path(tmp) / 'test'), *wayland_flags()], check=True)
            subprocess.run([str(Path(tmp) / 'test')], check=True, timeout=30)


if __name__ == '__main__':
    unittest.main()
