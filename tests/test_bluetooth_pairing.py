import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/bluetooth-pair.c'

HARNESS = r'''
#include "bluetooth-pair.c"

#include <assert.h>
#include <sys/socket.h>

static void test_passkey_and_pin_validation(void)
{
	uint32_t pk = 999;

	/* Passkey: valid */
	assert(validate_passkey("0", &pk) && pk == 0);
	assert(validate_passkey("000042", &pk) && pk == 42);
	assert(validate_passkey("999999", &pk) && pk == 999999);

	/* Passkey: invalid */
	assert(!validate_passkey(NULL, &pk));
	assert(!validate_passkey("", &pk));
	assert(!validate_passkey("1234567", &pk));
	assert(!validate_passkey("-1", &pk));
	assert(!validate_passkey("1.5", &pk));
	assert(!validate_passkey("123a", &pk));
	assert(!validate_passkey("\x80", &pk));

	/* PIN: valid */
	assert(validate_pin("0000"));
	assert(validate_pin("1234567890abcdef"));
	assert(validate_pin(" !~"));

	/* PIN: invalid */
	assert(!validate_pin(NULL));
	assert(!validate_pin(""));
	assert(!validate_pin("aaaaaaaaaaaaaaaaa")); /* 17 chars */
	assert(!validate_pin("\n"));
	assert(!validate_pin("\x7f"));
	assert(!validate_pin("\x80"));
}

static void test_needs_repair_and_mac(void)
{
	struct dev_props p;

	memset(&p, 0, sizeof(p));
	assert(!needs_repair(&p));

	p.paired = true;
	p.bonded = false;
	assert(needs_repair(&p));

	memset(&p, 0, sizeof(p));
	p.trusted = true;
	p.bonded = false;
	assert(needs_repair(&p));

	memset(&p, 0, sizeof(p));
	p.paired = true;
	p.trusted = true;
	p.bonded = true;
	assert(!needs_repair(&p));

	assert(is_valid_mac("AA:BB:CC:DD:EE:FF"));
	assert(is_valid_mac("aa:bb:cc:dd:ee:ff"));
	assert(!is_valid_mac("AA:BB:CC:DD:EE"));
	assert(!is_valid_mac("AA-BB-CC-DD-EE-FF"));
	assert(!is_valid_mac("GG:BB:CC:DD:EE:FF"));
	assert(!is_valid_mac(""));
}

static void test_stdin_json_parsing(void)
{
	struct stdin_msg m;
	uint32_t pk = 0;

	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"abc\",\"accept\":true,\"value\":\"000042\"}", &m));
	assert(strcmp(m.action, "reply") == 0);
	assert(strcmp(m.id, "abc") == 0);
	assert(m.has_accept && m.accept);
	assert(m.has_value_str && strcmp(m.value, "000042") == 0);

	assert(parse_stdin_json("{\"action\":\"cancel\"}", &m));
	assert(strcmp(m.action, "cancel") == 0);
	assert(!m.has_accept && !m.has_value_str);

	/* Non-string values (null, true, number) must not be accepted as string codes */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"x\",\"accept\":true,\"value\":null}", &m));
	assert(!m.has_value_str);
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"x\",\"accept\":true,\"value\":true}", &m));
	assert(!m.has_value_str);
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"x\",\"accept\":true,\"value\":42}", &m));
	assert(!m.has_value_str);

	/* Arabic-Indic digit \u0661 must be rejected as non-ASCII passkey */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"x\",\"accept\":true,\"value\":\"\\u0661\"}", &m));
	assert(m.has_value_str);
	assert(!validate_passkey(m.value, &pk));

	/* Malformed JSON */
	assert(!parse_stdin_json("not json", &m));
	assert(!parse_stdin_json("{\"action\":\"reply\"", &m));
}

static void test_prompt_broker_confirmation_and_stale_reply(void)
{
	struct session s;
	struct stdin_msg m;

	memset(&s, 0, sizeof(s));
	s.prompt_kind = PROMPT_CONFIRM;
	snprintf(s.prompt_id, sizeof(s.prompt_id), "req123");

	/* Stale reply does nothing */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"stale\",\"accept\":true}", &m));
	handle_reply(&s, &m);
	assert(s.prompt_kind == PROMPT_CONFIRM);

	/* Matching reply approves and clears */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"req123\",\"accept\":true}", &m));
	handle_reply(&s, &m);
	assert(s.prompt_kind == PROMPT_NONE);
}

static void test_prompt_broker_rejection_and_cancel(void)
{
	struct session s;
	struct stdin_msg m;

	memset(&s, 0, sizeof(s));
	s.prompt_kind = PROMPT_AUTHORIZE;
	snprintf(s.prompt_id, sizeof(s.prompt_id), "auth1");

	/* Reject clears pending */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"auth1\",\"accept\":false}", &m));
	handle_reply(&s, &m);
	assert(s.prompt_kind == PROMPT_NONE);

	/* Cancel clears pending */
	s.prompt_kind = PROMPT_AUTHORIZE;
	snprintf(s.prompt_id, sizeof(s.prompt_id), "auth2");
	clear_prompt(&s, true);
	assert(s.prompt_kind == PROMPT_NONE);
}

static void test_invalid_passkey_can_be_corrected_without_leaking(void)
{
	struct session s;
	struct stdin_msg m;

	memset(&s, 0, sizeof(s));
	s.prompt_kind = PROMPT_PASSKEY;
	snprintf(s.prompt_id, sizeof(s.prompt_id), "pk1");

	/* Invalid passkey leaves prompt pending and emits validation_error without value */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"pk1\",\"accept\":true,\"value\":\"9999999\"}", &m));
	handle_reply(&s, &m);
	assert(s.prompt_kind == PROMPT_PASSKEY);

	/* Valid passkey clears prompt */
	assert(parse_stdin_json("{\"action\":\"reply\",\"id\":\"pk1\",\"accept\":true,\"value\":\"000042\"}", &m));
	handle_reply(&s, &m);
	assert(s.prompt_kind == PROMPT_NONE);
}

static void test_device_names_escape_every_utf8_width(void)
{
	/* 1-, 2-, 3- and 4-byte UTF-8 (an emoji), then a name cut inside an emoji. */
	emit_msg("device", "name", "A \xc3\x9c \xe2\x9c\x93 \xf0\x9f\x8e\xa7");
	emit_msg("device", "name", "cut \xf0\x9f\x8e");
}

static void test_connect_poll_window_and_connected_fallback(void)
{
	struct dev_props p;

	memset(&p, 0, sizeof(p));
	p.bonded = true;
	p.connected = true;
	p.services_resolved = true;
	assert(evaluate_connect_poll(true, &p, 1) == CONNECT_POLL_DONE);

	/* Slow multi-profile SDP: still retries past the old 20-attempt (5 s) cap. */
	p.services_resolved = false;
	assert(evaluate_connect_poll(true, &p, 20) == CONNECT_POLL_RETRY);
	assert(evaluate_connect_poll(true, &p, CONNECT_POLL_MAX - 1) == CONNECT_POLL_RETRY);

	/* Resolves before deadline -> done immediately. */
	p.services_resolved = true;
	assert(evaluate_connect_poll(true, &p, 35) == CONNECT_POLL_DONE);

	/* Still bonded + connected at deadline without full GATT resolve -> done. */
	p.services_resolved = false;
	assert(evaluate_connect_poll(true, &p, CONNECT_POLL_MAX) == CONNECT_POLL_DONE);

	/* Not connected at deadline -> failure. */
	p.connected = false;
	assert(evaluate_connect_poll(true, &p, CONNECT_POLL_MAX) == CONNECT_POLL_FAILED);

	/* Unbonded or failed property read at deadline -> failure. */
	p.connected = true;
	p.bonded = false;
	assert(evaluate_connect_poll(true, &p, CONNECT_POLL_MAX) == CONNECT_POLL_FAILED);
	p.bonded = true;
	assert(evaluate_connect_poll(false, &p, CONNECT_POLL_MAX) == CONNECT_POLL_FAILED);
}

static void test_parse_device_props_returns_zero_on_success(void)
{
	int fds[2];
	sd_bus *bus = NULL;
	sd_bus_message *m = NULL;
	struct dev_props p;
	int r;

	assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fds) == 0);
	assert(sd_bus_new(&bus) >= 0);
	assert(sd_bus_set_fd(bus, fds[0], fds[0]) >= 0);
	assert(sd_bus_start(bus) >= 0);
	assert(sd_bus_message_new_signal(bus, &m, "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF",
					 "org.bluez.Device1", "Test") >= 0);
	assert(sd_bus_message_open_container(m, 'a', "{sv}") >= 0);
	assert(sd_bus_message_append(m, "{sv}", "Bonded", "b", 1) >= 0);
	assert(sd_bus_message_append(m, "{sv}", "Connected", "b", 1) >= 0);
	assert(sd_bus_message_append(m, "{sv}", "ServicesResolved", "b", 1) >= 0);
	assert(sd_bus_message_close_container(m) >= 0);
	assert(sd_bus_message_seal(m, 1, 0) >= 0);
	assert(sd_bus_message_rewind(m, 1) >= 0);

	/*
	 * sd_bus_message_exit_container() returns +1 on success in libsystemd;
	 * parse_device_props_dict() must normalize success to 0 so callers
	 * checking == 0 or >= 0 never treat a valid GetAll reply as an error.
	 */
	r = parse_device_props_dict(m, &p);
	assert(r == 0);
	assert(p.bonded);
	assert(p.connected);
	assert(p.services_resolved);

	sd_bus_message_unref(m);
	sd_bus_unref(bus);
	close(fds[1]);
}

int main(void)
{
	test_passkey_and_pin_validation();
	test_device_names_escape_every_utf8_width();
	test_needs_repair_and_mac();
	test_stdin_json_parsing();
	test_prompt_broker_confirmation_and_stale_reply();
	test_prompt_broker_rejection_and_cancel();
	test_invalid_passkey_can_be_corrected_without_leaking();
	test_connect_poll_window_and_connected_fallback();
	test_parse_device_props_returns_zero_on_success();
	return 0;
}
'''


def _has_libsystemd():
    if not shutil.which('cc') or not shutil.which('pkg-config'):
        return False
    return subprocess.run(['pkg-config', '--exists', 'libsystemd'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


@unittest.skipUnless(_has_libsystemd(), 'cc and libsystemd development headers are required')
class PairingPolicyTests(unittest.TestCase):
    def test_c_pairing_policy_and_prompt_broker(self):
        cflags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libsystemd'], text=True).split()
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / 'test_bt.c'
            binary = Path(tmp) / 'test_bt'
            harness.write_text(HARNESS)
            subprocess.run(
                ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-std=c99',
                 '-DBLUETOOTH_PAIR_TEST', '-I', str(SOURCE.parent),
                 str(harness), '-o', str(binary), *cflags],
                check=True,
            )
            result = subprocess.run([str(binary)], capture_output=True, text=True, check=True)
            lines = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
            self.assertIn({'event': 'clear'}, lines)
            self.assertIn({'event': 'validation_error', 'message': 'Enter up to six digits'}, lines)
            self.assertNotIn('9999999', result.stdout)
            self.assertIn({'event': 'device', 'name': 'A \u00dc \u2713 \U0001f3a7'}, lines)
            self.assertIn('\\ud83c\\udfa7', result.stdout)
            self.assertIn({'event': 'device', 'name': 'cut \ufffd\ufffd\ufffd'}, lines)


def _wire_test_missing():
    """What the fake-BlueZ wire test lacks here, or None. CI has all of it
    (OMARCHY_TEST_REQUIRE_SD_BUS), so there it never skips unnoticed."""
    if not _has_libsystemd():
        return 'cc and libsystemd development headers'
    if not shutil.which('dbus-daemon'):
        return 'dbus-daemon'
    if importlib.util.find_spec('dbus_next') is None:
        return 'the dbus-next module'
    return None


class PairingWireTests(unittest.TestCase):
    def test_helper_against_a_fake_bluez(self):
        """Every pairing case end to end over D-Bus: prompts, connect, cleanup.

        Among them a device whose link pairing left up with its services
        read (Magic Mouse, Magic Keyboard): the helper must still connect
        it, or it never works as an input device."""
        missing = _wire_test_missing()
        if missing:
            if os.environ.get('OMARCHY_TEST_REQUIRE_SD_BUS'):
                self.fail('The wire test needs ' + missing)
            self.skipTest(missing + ' missing')
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libsystemd'], text=True).split()
        with tempfile.TemporaryDirectory() as tmp:
            helper = Path(tmp) / 'omarchy-bluetooth-pair'
            subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE),
                            *flags, '-o', str(helper)], check=True)
            result = subprocess.run([sys.executable, str(PROJECT / 'tests/native_bluetooth_pairing.py')],
                                    env={**os.environ, 'OMARCHY_BLUETOOTH_PAIR': str(helper)},
                                    capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cases = [json.loads(line)['case'] for line in result.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(cases, ['confirm', 'passkey', 'pin', 'display', 'cancel', 'eof', 'reject',
                                 'unbonded', 'repair', 'repair_reject', 'bonded', 'linkup'])


class PairingPackagingTests(unittest.TestCase):
    def test_named_release_bindings_and_brightness_repeat(self):
        tree = ET.fromstring((PROJECT / 'desktop/shell/labwc-rc.xml').read_bytes())
        for key, command in (('Super_L', 'omarchy-shell omarchy.dock apps'),
                             ('Super_R', 'omarchy-shell omarchy.dock apps'),
                             ('XF86HomePage', 'omarchy-shell omarchy.dock apps')):
            bindings = tree.findall("./keyboard/keybind[@key='%s']" % key)
            self.assertEqual(len(bindings), 1)
            if key == 'XF86HomePage':
                # Home's action comes from omarchy-powerd (the button itself);
                # labwc only keeps the key from the focused app.
                self.assertIsNone(bindings[0].get('onRelease'))
                self.assertEqual(bindings[0].find('action').get('command'), '/usr/bin/true')
                self.assertIn('source "${OMARCHY_PATH:?}/bin/omarchy-shell" shell home', (PROJECT / 'desktop/shell/bin/omarchy-home-button').read_text())
                continue
            self.assertEqual(bindings[0].get('onRelease'), 'yes')
            self.assertEqual(bindings[0].find('action').get('command'), command)
        for key in ('XF86AudioRaiseVolume', 'XF86AudioLowerVolume'):
            self.assertIsNone(tree.find("./keyboard/keybind[@key='%s']" % key).get('onRelease'))

    def test_public_sources_include_isolated_ui_and_pair_helper(self):
        # The whole Omarchy tree is the package's, the pairing UI with it.
        for name in ('bin/omarchy-bluetooth-device', 'shell/plugins/panels/bluetooth/Panel.qml',
                     'shell/bluetooth-pairing/shell.qml'):
            self.assertTrue((PROJECT / 'desktop/shell' / name).is_file(), name)
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-bluetooth-pair'][1], 0o755)
        self.assertFalse(any(k.startswith('usr/lib/omarchy-bluetooth/') for k in files))


class Reconnect(unittest.TestCase):
    def test_bonded_devices_can_reconnect_quickly(self):
        conf = (PROJECT / 'system/overlay/etc/bluetooth/main.conf').read_text()
        self.assertIn('FastConnectable = true', conf)
        self.assertIn('AutoEnable = true', conf)

    def test_device_uses_a_private_address(self):
        conf = (PROJECT / 'system/overlay/etc/bluetooth/main.conf').read_text()
        self.assertIn('Privacy = device', conf)


class InputValidation(unittest.TestCase):
    def test_the_wire_tests_bring_their_own_dbus_library_in_both_modes(self):
        # The package has no /usr/lib/omarchy-bluetooth any more, so
        # `desktop/test-input --artifact-only` gives the test bus dbus-next
        # itself, as source mode does.
        launcher = (PROJECT / 'desktop/test-input').read_text()
        container = (PROJECT / 'desktop/test-input-in-container').read_text()
        mapped = launcher.index("args.dbus_next: '/source/dbus_next'")
        self.assertLess(mapped, launcher.index('if not args.artifact_only:\n        sources.update'))
        self.assertNotIn('public_root', launcher)
        self.assertNotIn('/usr/lib/omarchy-bluetooth', container)
        self.assertLess(container.index('cp -a /source/dbus_next /candidate/tmp/wire-lib/'),
                        container.index('if test "${OMA_INPUT_ARTIFACT_ONLY:-0}" = 1'))
        self.assertEqual(container.count('PYTHONPATH=/tmp/wire-lib'), 2)
