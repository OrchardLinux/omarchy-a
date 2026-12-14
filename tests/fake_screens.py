"""A stand-in for orchard's /usr/lib/orchard/screens.json in the tests.

Orchard's platform layer writes the real file (producers/platform_layer.py)
from Apple's data. These entries carry the same numbers for a few boards: the
iPhone XS Max, XS and XR, an 11-inch and a 12.9-inch iPad Pro with rounded
corners, the iPhone X, whose device tree gives no corner radius, and (SQUARE)
plain rectangular screens with their scale and panel size alone. The
outline orchard also carries is left out: nothing here reads it.
"""
import json

XS_MAX = {'compatible': 'apple,d331p', 'scale': 3, 'corner_radius': 39, 'width': 1242, 'height': 2688,
          'notch': {'left': 283, 'right': 959, 'bottom': 90}}
XS = {'compatible': 'apple,d321', 'scale': 3, 'corner_radius': 39, 'width': 1125, 'height': 2436,
      'notch': {'left': 226, 'right': 911, 'bottom': 90}}
XR = {'compatible': 'apple,n841', 'scale': 2, 'corner_radius': 41.5, 'width': 828, 'height': 1792,
      'notch': {'left': 167, 'right': 661, 'bottom': 66}}
IPAD_PRO_11 = {'compatible': 'apple,j317', 'scale': 2, 'corner_radius': 18, 'width': 1668, 'height': 2388}
IPAD_PRO_12 = {'compatible': 'apple,j320', 'scale': 2, 'corner_radius': 18, 'width': 2048, 'height': 2732}
IPHONE_X = {'compatible': 'apple,d22', 'scale': 3, 'width': 1125, 'height': 2436,
            'notch': {'left': 226, 'right': 911, 'bottom': 90}}

# Plain rectangles: their scale and panel alone. The Plus phones start at 2.5
# (iOS draws them at 3x and shrinks the drawing to their panel, pixels_per_point).
IPAD_6 = {'compatible': 'apple,j71b', 'scale': 2, 'width': 1536, 'height': 2048}
IPAD_7 = {'compatible': 'apple,j171', 'scale': 2, 'width': 1620, 'height': 2160}
IPHONE_7 = {'compatible': 'apple,d10', 'scale': 2, 'width': 750, 'height': 1334}
IPHONE_8_PLUS = {'compatible': 'apple,d21', 'scale': 2.5, 'artwork_scale': 3, 'pixels_per_point': 2.6087, 'width': 1080, 'height': 1920}
IPOD_6 = {'compatible': 'apple,n102', 'scale': 2, 'width': 640, 'height': 1136}
# A board whose panel size Apple's data in reach does not give (an A7 iPad).
IPAD_AIR = {'compatible': 'apple,j71', 'scale': 2}

ENTRIES = (XS_MAX, XS, XR, IPAD_PRO_11, IPAD_PRO_12, IPHONE_X)
SQUARE = (IPAD_6, IPAD_7, IPHONE_7, IPHONE_8_PLUS, IPOD_6, IPAD_AIR)
# The boards' own compatibles, most specific first, as the device tree lists them.
BOARDS = {entry['compatible']: [entry['compatible'], 'apple,soc', 'apple,arm-platform'] for entry in ENTRIES + SQUARE}


def text(entries=ENTRIES):
    return json.dumps({'schema': 1, 'units': 'as orchard writes them',
                       'screens': sorted(entries, key=lambda entry: entry['compatible'])}, indent=1) + '\n'


def write(path, entries=ENTRIES):
    path.write_text(text(entries))
    return path


def compatible(path, entry):
    """The board's /sys/firmware/devicetree/base/compatible: NUL-terminated strings."""
    path.write_bytes(b''.join(c.encode() + b'\0' for c in BOARDS[entry['compatible']]))
    return path
