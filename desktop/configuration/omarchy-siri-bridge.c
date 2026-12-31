#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/hidraw.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define SCALE 0.9
#define TICKS 2000.0
#define STEP 560.0
#define LOCK 140.0
#define LOCK_RATIO 1.5
#define TURN 1.25
#define BACK 1.4
#define PACE 0.12
#define SETTLE 3
#define GUARD 2
#define PAD_BUF 8

enum { BTN_TV = 0x01, BTN_VOLUP = 0x02, BTN_VOLDWN = 0x04, BTN_PLAY = 0x08,
       BTN_SIRI = 0x10, BTN_MENU = 0x20, BTN_CLICK = 0x80 };

static const int key_codes[] = {
    1, 28, 172, 164, 115, 114, 103, 108, 105, 106
};
enum { K_ESC, K_ENTER, K_HOME, K_PLAY, K_VOLUP, K_VOLDWN, K_UP, K_DOWN, K_LEFT, K_RIGHT };

struct one_euro {
    double mc, beta, dc, x, dx, t;
    int has;
};

struct gesture {
    int down, n, buf_n, anchor_set, axis_x, axis_y;
    double anchor[2];
    double step_t;
    int last_dir;
    struct one_euro fx, fy;
    struct { double t, x, y; } buf[PAD_BUF];
};

struct bridge {
    int hid, kbd, mouse;
    int mode_mouse;
    unsigned int mask;
    double t;
    unsigned int clock;
    int clock_set, btn_down;
    struct gesture g;
    struct one_euro mx, my;
    int m_n, m_has;
    double mx_last, my_last;
};

static volatile sig_atomic_t running = 1;

static void on_signal(int sig)
{
    (void)sig;
    running = 0;
}

static double now_sec(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void reset_filter(struct one_euro *f)
{
    memset(f, 0, sizeof(*f));
    f->mc = 1.5;
    f->beta = 0.004;
    f->dc = 1.0;
}

static double filter(struct one_euro *f, double t, double x)
{
    double a, dt, dx, cutoff;
    if (!f->has || t <= f->t) {
        f->x = x;
        f->t = t;
        f->dx = 0;
        f->has = 1;
        return x;
    }
    dt = t - f->t;
    dx = (x - f->x) / dt;
    a = 2 * M_PI * f->dc * dt / (2 * M_PI * f->dc * dt + 1);
    f->dx += a * (dx - f->dx);
    cutoff = f->mc + f->beta * fabs(f->dx);
    a = 2 * M_PI * cutoff * dt / (2 * M_PI * cutoff * dt + 1);
    f->x += a * (x - f->x);
    f->t = t;
    return f->x;
}

static int uinput_open(const char *name, const int *keys, int nkeys, int mouse)
{
    struct uinput_setup us;
    int fd = open("/dev/uinput", O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    int i;
    if (fd < 0) {
        perror("open /dev/uinput");
        return -1;
    }
    if (ioctl(fd, UI_SET_EVBIT, EV_KEY) < 0)
        goto fail;
    if (mouse) {
        if (ioctl(fd, UI_SET_KEYBIT, BTN_LEFT) < 0 ||
            ioctl(fd, UI_SET_EVBIT, EV_REL) < 0 ||
            ioctl(fd, UI_SET_RELBIT, REL_X) < 0 ||
            ioctl(fd, UI_SET_RELBIT, REL_Y) < 0 ||
            ioctl(fd, UI_SET_RELBIT, REL_WHEEL) < 0)
            goto fail;
    } else {
        for (i = 0; i < nkeys; i++)
            if (ioctl(fd, UI_SET_KEYBIT, keys[i]) < 0)
                goto fail;
    }
    memset(&us, 0, sizeof(us));
    us.id.bustype = BUS_VIRTUAL;
    us.id.version = 1;
    snprintf(us.name, sizeof(us.name), "%s", name);
    if (ioctl(fd, UI_DEV_SETUP, &us) < 0 || ioctl(fd, UI_DEV_CREATE) < 0)
        goto fail;
    return fd;
fail:
    perror("uinput setup");
    close(fd);
    return -1;
}

static void emit(int fd, int type, int code, int value)
{
    struct input_event ev[2];
    memset(ev, 0, sizeof(ev));
    ev[0].type = type;
    ev[0].code = code;
    ev[0].value = value;
    ev[1].type = EV_SYN;
    if (write(fd, ev, sizeof(ev)) < 0 && errno != EAGAIN)
        perror("uinput write");
}

static void key_tap(int fd, int code)
{
    emit(fd, EV_KEY, code, 1);
    emit(fd, EV_KEY, code, 0);
}

static void mouse_button(struct bridge *b, int down)
{
    if (b->btn_down == down)
        return;
    b->btn_down = down;
    emit(b->mouse, EV_KEY, BTN_LEFT, down ? 1 : 0);
}

static void gesture_reset(struct gesture *g)
{
    memset(g, 0, sizeof(*g));
    reset_filter(&g->fx);
    reset_filter(&g->fy);
}

static void gesture_frame(struct bridge *b, double t, double x, double y, int down)
{
    struct gesture *g = &b->g;
    double fx, fy, dx, dy, d, need, now;
    int dir = 0, idx;
    if (down && !g->down) {
        memset(g, 0, sizeof(*g));
        reset_filter(&g->fx);
        reset_filter(&g->fy);
        g->down = 1;
    }
    if (!down) {
        if (g->down)
            gesture_reset(g);
        return;
    }
    g->n++;
    if (g->n <= SETTLE)
        return;
    if (g->buf_n < PAD_BUF) {
        g->buf[g->buf_n].t = t;
        g->buf[g->buf_n].x = x;
        g->buf[g->buf_n].y = y;
        g->buf_n++;
    }
    if (g->buf_n <= GUARD)
        return;
    {
        double it = g->buf[0].t, ix = g->buf[0].x, iy = g->buf[0].y;
        memmove(g->buf, g->buf + 1, (PAD_BUF - 1) * sizeof(g->buf[0]));
        g->buf_n--;
        fx = filter(&g->fx, it, ix);
        fy = filter(&g->fy, it, iy);
    }
    if (!g->anchor_set) {
        g->anchor[0] = fx;
        g->anchor[1] = fy;
        g->anchor_set = 1;
        return;
    }
    dx = fx - g->anchor[0];
    dy = fy - g->anchor[1];
    if (!g->axis_x && !g->axis_y && fmax(fabs(dx), fabs(dy)) >= LOCK) {
        if (fabs(dx) >= LOCK_RATIO * fabs(dy))
            g->axis_x = 1;
        else if (fabs(dy) >= LOCK_RATIO * fabs(dx))
            g->axis_y = 1;
    }
    if (g->axis_x && fabs(dy) >= TURN * STEP) {
        g->axis_y = 1;
        g->axis_x = 0;
        g->anchor[0] = fx;
        g->anchor_set = 0;
    } else if (g->axis_y && fabs(dx) >= TURN * STEP) {
        g->axis_x = 1;
        g->axis_y = 0;
        g->anchor[1] = fy;
        g->anchor_set = 0;
    }
    if (!g->anchor_set)
        return;
    d = g->axis_x ? fx - g->anchor[0] : fy - g->anchor[1];
    dir = g->axis_x ? (d > 0 ? K_RIGHT : K_LEFT) : (d > 0 ? K_UP : K_DOWN);
    need = STEP * (g->last_dir && dir != g->last_dir ? BACK : 1.0);
    now = now_sec();
    if (fabs(d) >= need && now >= g->step_t) {
        key_tap(b->kbd, key_codes[dir]);
        g->last_dir = dir;
        g->step_t = now + PACE;
        idx = g->axis_x ? 0 : 1;
        g->anchor[idx] = (g->axis_x ? fx : fy) -
            copysign(fmin(fabs(d) - STEP, STEP * 0.5), d);
        if (g->axis_x)
            g->anchor[1] = fy;
        else
            g->anchor[0] = fx;
    }
}

static void mouse_frame(struct bridge *b, double t, double x, double y, int down)
{
    double fx, fy, ix, iy;
    if (!down) {
        b->m_has = 0;
        b->m_n = 0;
        reset_filter(&b->mx);
        reset_filter(&b->my);
        return;
    }
    if (!b->m_has) {
        reset_filter(&b->mx);
        reset_filter(&b->my);
        b->m_n = 0;
    }
    fx = filter(&b->mx, t, x);
    fy = filter(&b->my, t, y);
    b->m_n++;
    if (!b->m_has || b->m_n <= 3) {
        b->m_has = 1;
        b->mx_last = fx;
        b->my_last = fy;
        return;
    }
    ix = round((fx - b->mx_last) * SCALE);
    iy = round(-(fy - b->my_last) * SCALE);
    b->mx_last = fx;
    b->my_last = fy;
    if (ix != 0 && ix >= -127 && ix <= 127)
        emit(b->mouse, EV_REL, REL_X, (int)ix);
    if (iy != 0 && iy >= -127 && iy <= 127)
        emit(b->mouse, EV_REL, REL_Y, (int)iy);
}

static void buttons(struct bridge *b, unsigned int mask)
{
    unsigned int pressed = mask & ~b->mask;
    unsigned int released = b->mask & ~mask;
    b->mask = mask;
    if (pressed & BTN_SIRI) {
        b->mode_mouse = !b->mode_mouse;
        mouse_button(b, 0);
        gesture_reset(&b->g);
    }
    if (b->mode_mouse) {
        if (pressed & BTN_CLICK)
            mouse_button(b, 1);
        if (released & BTN_CLICK)
            mouse_button(b, 0);
        if (pressed & BTN_VOLUP)
            emit(b->mouse, EV_REL, REL_WHEEL, 1);
        if (pressed & BTN_VOLDWN)
            emit(b->mouse, EV_REL, REL_WHEEL, -1);
        if (pressed & BTN_MENU)
            key_tap(b->kbd, key_codes[K_ESC]);
    } else {
        if (pressed & BTN_CLICK)
            key_tap(b->kbd, key_codes[K_ENTER]);
        if (pressed & BTN_MENU)
            key_tap(b->kbd, key_codes[K_ESC]);
        if (pressed & BTN_TV)
            key_tap(b->kbd, key_codes[K_HOME]);
        if (pressed & BTN_PLAY)
            key_tap(b->kbd, key_codes[K_PLAY]);
        if (pressed & BTN_VOLUP)
            key_tap(b->kbd, key_codes[K_VOLUP]);
        if (pressed & BTN_VOLDWN)
            key_tap(b->kbd, key_codes[K_VOLDWN]);
    }
}

static int open_remote(void)
{
    static const char *const prefix = "/sys/class/hidraw/hidraw";
    unsigned char unlock[2] = { 0xf0, 0xaf };
    int i;
    for (i = 0; i < 8; i++) {
        char uevent[128], dev[64], line[256];
        FILE *f;
        int match = 0, fd;
        snprintf(uevent, sizeof(uevent), "%s%d/device/uevent", prefix, i);
        f = fopen(uevent, "r");
        if (!f)
            continue;
        while (fgets(line, sizeof(line), f)) {
            if (!strncmp(line, "HID_ID=", 7) &&
                (strstr(line, "0000004C:00000266") ||
                 strstr(line, "0000004C:0000026D")))
                match = 1;
        }
        fclose(f);
        if (!match)
            continue;
        snprintf(dev, sizeof(dev), "/dev/hidraw%d", i);
        fd = open(dev, O_RDWR | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0)
            continue;
        if (ioctl(fd, HIDIOCSFEATURE(sizeof(unlock)), unlock) < 0)
            perror("HIDIOCSFEATURE unlock");
        return fd;
    }
    return -1;
}

int main(void)
{
    struct bridge b;
    struct pollfd pfd;
    unsigned char r[1024];
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);
    memset(&b, 0, sizeof(b));
    b.hid = open_remote();
    if (b.hid < 0) {
        fprintf(stderr, "omarchy-siri-bridge: no gen-1 Siri Remote found\n");
        return 1;
    }
    b.kbd = uinput_open("open-appleremote", key_codes,
                        sizeof(key_codes) / sizeof(key_codes[0]), 0);
    b.mouse = uinput_open("open-appleremote-mouse", NULL, 0, 1);
    if (b.kbd < 0 || b.mouse < 0) {
        if (b.kbd >= 0) { ioctl(b.kbd, UI_DEV_DESTROY); close(b.kbd); }
        if (b.mouse >= 0) { ioctl(b.mouse, UI_DEV_DESTROY); close(b.mouse); }
        close(b.hid);
        return 1;
    }
    reset_filter(&b.mx);
    reset_filter(&b.my);
    reset_filter(&b.g.fx);
    reset_filter(&b.g.fy);
    pfd.fd = b.hid;
    pfd.events = POLLIN;
    while (running) {
        int n = poll(&pfd, 1, 500);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        if (n == 0)
            continue;
        n = read(b.hid, r, sizeof(r));
        if (n <= 0)
            break;
        if (n < 3 || r[0] != 0xFC)
            continue;
        if (r[2] != b.mask)
            buttons(&b, r[2]);
        if (r[1] == 0x10)
            continue;
        if (r[1] && n >= 14 && r[3] == 0x32) {
            unsigned int clk = (unsigned int)r[4] | ((unsigned int)r[5] << 8);
            int nf = r[1], x, y, state;
            const unsigned char *f0;
            if (b.clock_set)
                b.t += (double)((clk - (unsigned int)b.clock) & 0xFFFF) / TICKS;
            b.clock = clk;
            b.clock_set = 1;
            if (nf > 2)
                nf = 2;
            if ((n - 7) / 7 < nf)
                nf = (n - 7) / 7;
            if (nf <= 0)
                continue;
            f0 = r + 7;
            x = (int)(f0[0] | ((f0[1] & 15) << 8));
            y = (int)((f0[1] >> 4) | (f0[2] << 4));
            if (x >= 2048) x -= 4096;
            if (y >= 2048) y -= 4096;
            state = f0[6] & 7;
            if (b.mode_mouse)
                mouse_frame(&b, b.t, (double)x, (double)y, state >= 3 && state <= 6);
            else
                gesture_frame(&b, b.t, (double)x, (double)y, state >= 3 && state <= 6);
        }
    }
    if (b.btn_down)
        emit(b.mouse, EV_KEY, BTN_LEFT, 0);
    ioctl(b.kbd, UI_DEV_DESTROY);
    ioctl(b.mouse, UI_DEV_DESTROY);
    close(b.kbd);
    close(b.mouse);
    close(b.hid);
    return 0;
}
