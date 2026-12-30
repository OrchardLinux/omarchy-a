import fcntl
import os
import struct

from appleremote import device, keys
from appleremote.decode import Decoder, Touch
from appleremote.gestures import Gestures, OneEuro

SCALE = 0.9
EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_WHEEL = 0, 1, 8
BTN_LEFT = 0x110
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
UI_DEV_SETUP, UI_DEV_CREATE = 0x405C5503, 0x5501
EVENT = "llHHi"


def as_dict(ev):
    d = {"kind": type(ev).__name__.lower()}
    d.update((k, v.hex() if isinstance(v, bytes) else v) for k, v in ev._asdict().items())
    return d


class Mouse:
    def __init__(self):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(self.fd, UI_SET_KEYBIT, BTN_LEFT)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
        for code in (REL_X, REL_Y, REL_WHEEL):
            fcntl.ioctl(self.fd, UI_SET_RELBIT, code)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, struct.pack("HHHH80sI", 0x06, 0, 0, 1, b"open-appleremote-mouse", 0))
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        self.fx, self.fy = OneEuro(), OneEuro()
        self.last = None
        self.n = 0
        self.btn = False

    def reset(self):
        if self.btn:
            self.button(False)
        self.fx, self.fy = OneEuro(), OneEuro()
        self.last = None
        self.n = 0

    def emit(self, typ, code, value):
        os.write(self.fd, struct.pack(EVENT, 0, 0, typ, code, value) + struct.pack(EVENT, 0, 0, EV_SYN, 0, 0))

    def button(self, down):
        self.btn = down
        self.emit(EV_KEY, BTN_LEFT, 1 if down else 0)

    def wheel(self, steps):
        self.emit(EV_REL, REL_WHEEL, steps)

    def frame(self, t, x, y, down):
        if not down:
            self.reset()
            return
        if self.last is None:
            self.fx, self.fy = OneEuro(), OneEuro()
            self.n = 0
        fx, fy = self.fx(t, x), self.fy(t, y)
        self.n += 1
        if self.last is None or self.n <= 3:
            self.last = (fx, fy)
            return
        dx, dy = fx - self.last[0], fy - self.last[1]
        self.last = (fx, fy)
        ix = max(-127, min(127, round(dx * SCALE)))
        iy = max(-127, min(127, round(-dy * SCALE)))
        if ix:
            self.emit(EV_REL, REL_X, ix)
        if iy:
            self.emit(EV_REL, REL_Y, iy)

    def close(self):
        os.close(self.fd)


def main():
    kb = keys.Keyboard(keys.keymap({"siri": None}))
    mouse = Mouse()
    dec = Decoder()
    eng = Gestures(lambda kind, **f: kb(dict(kind="gesture", type=kind, **f)), clock=lambda: now)
    mode = "pad"
    print("mode: pad", flush=True)
    now = 0.0
    try:
        for now, r in device.reports():
            for ev in dec(r):
                d = as_dict(ev)
                if d["kind"] == "buttons":
                    if "siri" in d["pressed"]:
                        mode = "mouse" if mode == "pad" else "pad"
                        mouse.reset()
                        print("mode: " + mode, flush=True)
                        if mode == "mouse":
                            for code in list(kb.keys.values()):
                                kb.send(code, 0)
                    if mode == "mouse":
                        if "click" in d["pressed"]:
                            mouse.button(True)
                        if "click" in d["released"]:
                            mouse.button(False)
                        if "volup" in d["pressed"]:
                            mouse.wheel(1)
                        if "voldown" in d["pressed"]:
                            mouse.wheel(-1)
                        if "menu" in d["pressed"]:
                            kb.send(keys.NAMES["KEY_ESC"], 1, 0)
                    else:
                        kb(d)
                elif mode == "mouse" and isinstance(ev, Touch):
                    mouse.frame(ev.t, ev.x, ev.y, ev.down)
                elif mode == "pad":
                    kb(d)
                    if isinstance(ev, Touch):
                        eng.frame(ev.t, ev.x, ev.y, ev.down)
            if mode == "pad":
                eng.tick()
    finally:
        mouse.close()
        os.close(kb.fd)


if __name__ == "__main__":
    main()
