"""omarchy-wifi-wake against a stand-in wpa_supplicant and NetworkManager on a private bus.

native_wifi_wake.py PROGRAM: runs every case at once, each on a bus of its own; test_wifi_wake.py starts it.
"""
import asyncio
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus

WPA, NM = 'fi.w1.wpa_supplicant1', 'org.freedesktop.NetworkManager'
WPA_PATH, NM_PATH = '/fi/w1/wpa_supplicant1', '/org/freedesktop/NetworkManager'
IFACE, AP = WPA_PATH + '/Interfaces/7', NM_PATH + '/AccessPoint/1'
WIFI, OTHER = NM_PATH + '/Devices/4', NM_PATH + '/Devices/2'
SHORT = {'Type': 'active', 'Channels': [[5240, 20], [2437, 20]]}
FULL = {'Type': 'active'}

# case: (channel the network is on now, scans expected, notes expected afterwards)
CASES = {
    'same-place': (5240, [SHORT], ['5240', '2437']),
    'channel-changed': (5745, [SHORT, FULL], ['5745', '5240', '2437']),
    # No notes yet: NetworkManager's own search, and the channel is learned.
    'first-time': (5240, [], ['5240']),
    # Only NetworkManager's search names hidden networks, so it stays with it.
    'hidden-network-saved': (2412, [SHORT], ['2412', '5240', '2437']),
    # Found, but NetworkManager joins nothing: neither does this.
    'disconnected-by-hand': (5240, [SHORT], ['5240', '2437']),
    # Another device comes up first: its state teaches nothing.
    'other-device-first': (5240, [SHORT], ['5240', '2437']),
    # NetworkManager is slow to ask: the short search repeats, never the full one.
    'networkmanager-late': (5240, None, ['5240', '2437']),
    'no-wifi': (5240, [], ['5240', '2437']),
}


def profile(ssid, autoconnect=None, hidden=None):
    connection = {'id': Variant('s', 'a name')}
    wireless = {'ssid': Variant('ay', ssid), 'mode': Variant('s', 'infrastructure')}
    if autoconnect is not None:
        connection['autoconnect'] = Variant('b', autoconnect)
    if hidden is not None:
        wireless['hidden'] = Variant('b', hidden)
    return {'connection': connection, '802-11-wireless': wireless,
            'ipv4': {'address-data': Variant('aa{sv}', []), 'method': Variant('s', 'auto')}}


class StandIn:
    def __init__(self, bus, case):
        self.bus, self.case, self.now_on = bus, case, CASES[case][0]
        self.scans, self.other_calls = [], []
        self.profiles = [{'connection': {'id': Variant('s', 'lo')}}, profile(b'Elsewhere'),
                         profile(b'Home', autoconnect=True), profile(b'Not by itself', autoconnect=False)]
        if case == 'hidden-network-saved':
            self.profiles.append(profile(b'Hidden', hidden=True))
        bus.add_message_handler(self.answer)

    def after(self, ms, call, *args):
        asyncio.get_running_loop().call_later(ms / 1000, call, *args)

    def signal(self, path, interface, member, signature, body):
        self.bus.send(Message.new_signal(path, interface, member, signature, body))

    def state(self, device, new, old):
        self.signal(device, NM + '.Device', 'StateChanged', 'uuu', [new, old, 0])

    def results(self, channels):
        for n, (ssid, freq) in enumerate(((b'Neighbour', 5240), (b'Not by itself', 5240), (b'Home', self.now_on))):
            if channels is None or freq in channels:
                self.signal(IFACE, WPA + '.Interface', 'BSSAdded', 'oa{sv}',
                            [f'{IFACE}/BSSs/{n}', {'SSID': Variant('ay', ssid), 'Frequency': Variant('q', freq)}])
        self.signal(IFACE, WPA + '.Interface', 'ScanDone', 'b', [True])
        if self.case in ('same-place', 'other-device-first') or (self.case == 'channel-changed' and channels is None):
            self.after(300, self.state, WIFI, 100, 90)

    def answer(self, message):
        if message.message_type != MessageType.METHOD_CALL:
            return None
        if message.member == 'Get':
            value = {'DeviceType': Variant('u', 2 if message.path == WIFI else 14), 'ActiveAccessPoint': Variant('o', AP),
                     'Frequency': Variant('u', self.now_on)}[message.body[1]]
            return Message.new_method_return(message, 'v', [value])
        if message.member == 'Scan':
            asked = {key: value.value for key, value in message.body[0].items()}
            self.scans.append(asked)
            self.after(110, self.results, [freq for freq, _ in asked['Channels']] if 'Channels' in asked else None)
            return Message.new_method_return(message)
        if message.member == 'GetDevices':
            return Message.new_method_return(message, 'ao', [[OTHER] if self.case == 'no-wifi' else [OTHER, WIFI]])
        if message.member == 'ListConnections':
            return Message.new_method_return(message, 'ao', [[f'{NM_PATH}/Settings/{n}' for n in range(len(self.profiles))]])
        if message.member == 'GetSettings':
            return Message.new_method_return(message, 'a{sa{sv}}', [self.profiles[int(message.path.rsplit('/', 1)[1])]])
        self.other_calls.append(message.member)
        return Message.new_error(message, 'org.freedesktop.DBus.Error.UnknownMethod', message.member)


async def run(program, case, root):
    _, expected_scans, expected_notes = CASES[case]
    notes = root / 'channels'
    if case != 'first-time':
        notes.write_text('5240\n2437\n')
    daemon = subprocess.Popen(['dbus-daemon', '--session', '--nofork', '--print-address=1'], stdout=subprocess.PIPE)
    helper = None
    try:
        address = daemon.stdout.readline().decode().strip()
        bus = await MessageBus(bus_address=address).connect()
        for name in (WPA, NM):
            await bus.request_name(name)
        world = StandIn(bus, case)
        helper = await asyncio.create_subprocess_exec(
            program, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, 'DBUS_SYSTEM_BUS_ADDRESS': address, 'WIFI_WAKE_NOTES': str(notes)})
        if case == 'other-device-first':
            world.after(700, world.state, OTHER, 100, 90)
        world.after(1000, world.signal, WPA_PATH, WPA, 'InterfaceAdded', 'oa{sv}', [IFACE, {'Ifname': Variant('s', 'wlan0')}])
        world.after(1200 if case == 'networkmanager-late' else 1060, world.state, WIFI, 30, 20)
        if case == 'networkmanager-late':
            world.after(1700, world.state, WIFI, 100, 90)
        if case in ('first-time', 'hidden-network-saved'):
            world.after(2600, world.state, WIFI, 100, 90)
        if case == 'disconnected-by-hand':
            world.after(4000, helper.terminate)
        said = (await asyncio.wait_for(helper.communicate(), 15))[1].decode()
        bus.disconnect()
    finally:
        if helper and helper.returncode is None:
            helper.kill()
            await helper.wait()
        daemon.terminate()
        daemon.wait(timeout=5)
        daemon.stdout.close()

    if expected_scans is None:
        assert 2 <= len(world.scans) <= 4 and all(scan == SHORT for scan in world.scans), (case, world.scans, said)
    else:
        assert world.scans == expected_scans, (case, world.scans, said)     # no network's name in any of them
    assert not world.other_calls, (case, world.other_calls)                 # it never joins anything
    assert notes.read_text().split() == expected_notes, (case, notes.read_text(), said)
    if notes.read_text() != '5240\n2437\n':
        assert stat.S_IMODE(notes.stat().st_mode) == 0o600, (case, 'the notes are readable by others')
    assert helper.returncode == (-15 if case == 'disconnected-by-hand' else 0), (case, helper.returncode, said)
    print(case, flush=True)


async def main():
    with tempfile.TemporaryDirectory() as directory:
        roots = {case: Path(directory) / case for case in CASES}
        for root in roots.values():
            root.mkdir()
        await asyncio.gather(*(run(sys.argv[1], case, root) for case, root in roots.items()))


if __name__ == '__main__':
    asyncio.run(main())
