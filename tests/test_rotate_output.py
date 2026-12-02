"""Replay SensorProxy orientations, raw motion and labwc exit against the native helper."""
import asyncio
import os
from pathlib import Path
import tempfile
import unittest

from dbus_next import PropertyAccess
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method

from session_replay import binary, replay

PROXY = 'net.hadess.SensorProxy'
RANDR = '''#!/bin/sh
if [ "$#" -eq 0 ]; then
  printf 'Unknown-1 "Apple panel"\\n  Enabled: yes\\n'
else
  echo "$*" >> "$RANDR_LOG"
fi
'''


class Sensor(ServiceInterface):
    def __init__(self):
        super().__init__(PROXY)
        self.light = self.light_claimed = False
        self.light_reads = 0
        self.available = True
        self.pose = 'undefined'
        self.claimed = False

    @dbus_property(access=PropertyAccess.READ)
    def HasAccelerometer(self) -> 'b':
        return self.available

    @dbus_property(access=PropertyAccess.READ)
    def HasAmbientLight(self) -> 'b':
        return self.light

    @dbus_property(access=PropertyAccess.READ)
    def LightLevel(self) -> 'd':
        self.light_reads += 1
        return 80.

    @dbus_property(access=PropertyAccess.READ)
    def LightLevelUnit(self) -> 's':
        return 'lux'

    @method()
    def ClaimLight(self):
        self.light_claimed = True

    @method()
    def ReleaseLight(self):
        self.light_claimed = False

    @dbus_property(access=PropertyAccess.READ)
    def AccelerometerOrientation(self) -> 's':
        return self.pose

    @method()
    def ClaimAccelerometer(self):
        self.claimed = True

    @method()
    def ReleaseAccelerometer(self):
        self.claimed = False

    def turn(self, pose):
        self.pose = pose
        self.emit_properties_changed({'AccelerometerOrientation': pose})


class RotateOutput(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root/'randr.log'
        self.lock = self.root/'config/omarchy/rotation-lock'
        self.lock.parent.mkdir(parents=True)
        randr = self.root/'wlr-randr'
        randr.write_text(RANDR)
        randr.chmod(0o755)
        self.daemon = await asyncio.create_subprocess_exec(
            'dbus-daemon', '--session', '--nofork', '--print-address=1', stdout=asyncio.subprocess.PIPE)
        address = (await self.daemon.stdout.readline()).decode().strip()
        self.bus = await MessageBus(bus_address=address).connect()
        self.sensor = Sensor()
        self.bus.export('/net/hadess/SensorProxy', self.sensor)
        self.compositor = await asyncio.create_subprocess_exec('sleep', '30')
        self.env = {**os.environ, 'PATH': f'{self.root}:{os.environ["PATH"]}',
                    'XDG_CONFIG_HOME': str(self.root/'config'), 'XDG_STATE_HOME': str(self.root/'state'),
                    'XDG_RUNTIME_DIR': str(self.root), 'RANDR_LOG': str(self.log),
                    'DBUS_SYSTEM_BUS_ADDRESS': address, 'LABWC_PID': str(self.compositor.pid),
                    'ROTATE_ACCEL': '/nonexistent', 'ROTATE_SETTLE': '0.1', 'ROTATE_COOLDOWN': '0'}
        self.child = None

    async def asyncTearDown(self):
        for p in (self.child, self.compositor):
            if p and p.returncode is None:
                p.terminate()
                await asyncio.wait_for(p.wait(), 3)
        self.bus.disconnect()
        await self.bus.wait_for_disconnect()
        self.daemon.terminate()
        await self.daemon.wait()

    async def until(self, condition):
        async with asyncio.timeout(4):
            while not condition():
                await asyncio.sleep(.02)

    def lines(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    async def start(self, owner=True):
        if owner:
            await self.bus.request_name(PROXY)
        self.child = await asyncio.create_subprocess_exec(binary(), env=self.env)
        await self.until(lambda: (self.root/'omarchy-keyboard.sock').exists())
        if owner and self.sensor.available:
            await self.until(lambda: self.sensor.claimed)

    async def test_held_orientations_become_transforms_of_the_panel(self):
        await self.start()
        for value in ('normal', 'left-up', 'bottom-up', 'undefined', 'right-up', 'normal'):
            self.sensor.turn(value)
            await asyncio.sleep(.3)
        self.assertEqual(self.lines(), [f'--output Unknown-1 --transform {value}'
                                        for value in ('normal','90','180','270','normal')])

    async def test_passing_through_an_orientation_rotates_once(self):
        self.sensor.pose = 'normal'
        await self.start()
        await self.until(lambda: len(self.lines()) == 1)
        self.sensor.turn('left-up')
        await asyncio.sleep(.02)
        self.sensor.turn('bottom-up')
        await asyncio.sleep(.3)
        self.sensor.turn('bottom-up')
        await asyncio.sleep(.2)
        self.assertEqual(self.lines(), ['--output Unknown-1 --transform normal', '--output Unknown-1 --transform 180'])

    async def test_lock_holds_the_orientation(self):
        self.lock.touch()
        self.sensor.pose = 'normal'
        await self.start()
        self.sensor.turn('left-up')
        await asyncio.sleep(.3)
        self.assertEqual(self.lines(), [])
        self.lock.unlink()
        await self.until(lambda: self.lines())
        self.assertEqual(self.lines(), ['--output Unknown-1 --transform 90'])

    async def test_ends_with_the_compositor(self):
        self.sensor.pose = 'normal'
        await self.start()
        await self.until(lambda: self.lines())
        self.compositor.terminate()
        await asyncio.wait_for(self.child.wait(), 3)
        self.assertFalse((self.root/'omarchy-keyboard.sock').exists())
        self.assertFalse(self.sensor.claimed)

    async def test_no_accelerometer_leaves_other_policies_available(self):
        self.sensor.available = False
        await self.start()
        await asyncio.sleep(.2)
        self.assertFalse(self.sensor.claimed)
        self.assertIsNone(self.child.returncode)
        self.assertEqual(self.lines(), [])

    async def test_proxy_arriving_after_login_claims_the_accelerometer(self):
        await self.start(owner=False)
        await asyncio.sleep(.2)
        self.assertEqual(self.lines(), [])
        self.sensor.pose = 'normal'
        await self.bus.request_name(PROXY)
        await self.until(lambda: self.lines())
        self.assertEqual(self.lines(), ['--output Unknown-1 --transform normal'])

    async def test_sensor_reader_ending_inside_a_session_is_restarted(self):
        panel = self.root/'backlight/panel'
        panel.mkdir(parents=True)
        (panel/'brightness').write_text('58')
        (panel/'max_brightness').write_text('100')
        (self.lock.parent/'als-brightness.conf').write_text('enabled=on')
        power = self.root/'power.sock'
        self.env.update(IPAD_ALS_BACKLIGHT_ROOT=str(panel.parent), IPAD_ALS_POWER_SOCKET=str(power))
        lit = True

        async def answer(reader, writer):
            request = await reader.readline()
            self.assertEqual(request, b'als-state\n')
            writer.write(b'lit\n' if lit else b'dark\n')
            await writer.drain()
            writer.close()

        server = await asyncio.start_unix_server(answer, path=power)
        self.addCleanup(server.close)
        self.sensor.light = True
        await self.start()
        await self.until(lambda: self.sensor.light_claimed)
        lit = False
        os.utime(power)
        await self.until(lambda: not self.sensor.light_claimed)
        reads = self.sensor.light_reads
        self.sensor.emit_properties_changed({}, ['LightLevel'])
        await asyncio.sleep(.2)
        self.assertEqual(self.sensor.light_reads, reads)
        lit = True
        os.utime(power)
        await self.until(lambda: self.sensor.light_claimed)
        await self.bus.release_name(PROXY)
        self.sensor.claimed = self.sensor.light_claimed = False
        self.sensor.pose = 'left-up'
        await self.bus.request_name(PROXY)
        await self.until(lambda: self.lines())
        self.assertTrue(self.sensor.claimed)
        self.assertTrue(self.sensor.light_claimed)
        self.assertEqual(self.lines(), ['--output Unknown-1 --transform 90'])


class RotationPolicy(unittest.TestCase):
    def setUp(self):
        self.send = replay(self, 'rotation')

    def test_repeated_messages_do_not_restart_stability_window(self):
        self.send('observe 0 left-up')
        self.send('observe .3 left-up')
        self.assertEqual(self.send('ready .41 0 0 -'), 'left-up')

    def test_cooldown_stops_flip_flopping(self):
        self.send('observe 0 normal')
        self.send('commit 1 normal')
        self.send('observe 1.1 left-up')
        self.assertEqual(self.send('ready 1.6 0 0 -'), '-')
        self.assertEqual(self.send('ready 1.8 0 0 -'), 'left-up')

    def test_undefined_cancels_and_unlock_uses_current_reading(self):
        self.send('observe 0 left-up')
        self.send('observe .5 undefined')
        self.assertEqual(self.send('ready 3 0 0 -'), '-')
        self.send('observe 4 right-up')
        self.assertEqual(self.send('ready 5 1 0 -'), '-')
        self.assertEqual(self.send('ready 6 0 0 -'), 'right-up')

    def test_still_turning_holds_a_settled_reading_for_a_bounded_time(self):
        self.send('observe 0 left-up')
        self.assertEqual(self.send('ready .45 0 0 -'), 'left-up')
        self.assertEqual(self.send('ready .45 0 1 -'), '-')
        self.send('observe .5 bottom-up')
        self.assertEqual(self.send('ready .6 0 1 -'), '-')
        self.assertEqual(self.send('ready .95 0 0 -'), 'bottom-up')
        self.assertEqual(self.send('ready 1.6 0 1 -'), 'bottom-up')

    def test_report_lagging_behind_gravity_is_waited_for(self):
        self.send('observe 0 right-up')
        self.assertEqual(self.send('ready .5 0 0 normal'), '-')
        for facing in ('right-up', '-'):
            self.assertEqual(self.send(f'ready .5 0 0 {facing}'), 'right-up')
        self.assertEqual(self.send('ready 1.7 0 0 normal'), 'right-up')
        self.send('observe 1.2 normal')
        self.assertEqual(self.send('ready 1.65 0 0 normal'), 'normal')

    def test_facing_follows_the_mount_matrix_and_gives_up_when_never_agreeing(self):
        self.send('matrix -1,0,0;0,-1,0;0,0,1')
        for raw, name in [('2000 65000 3000','normal'),('1000 -66000 600','bottom-up'),
                          ('57000 -2000 9000','right-up'),('-60000 900 9000','left-up')]:
            self.send(f'sample 0 {raw}')
            self.assertEqual(self.send('facing'), name)
        for _ in range(3):
            self.send('judged normal')
        self.assertEqual(self.send('facing'), '-')

    def test_turning_is_read_from_the_gravity_angle(self):
        for vectors, result in [(['65000 0 3000','60000 25000 3000','46000 46000 3000'], '1'),
                                (['65000 200 3000']*3, '0'), (['5000 1300 65900']*3, '0')]:
            send = replay(self, 'rotation')
            for t, raw in zip((0, .1, .2), vectors):
                send(f'sample {t} {raw}')
            self.assertEqual(send('turning'), result)
