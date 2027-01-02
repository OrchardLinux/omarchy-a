"""Named to load first: discovery then seals every test after it."""
import os
import resource
import subprocess
import unittest

import sealed


class SealedSession(unittest.TestCase):
    def test_a_command_without_a_stub_fails_the_test_that_ran_it(self):
        class Forgot(unittest.TestCase):
            def test_lock(self):
                subprocess.run(['omarchy-shell', 'lock', 'lock'])

        result = unittest.TestResult()
        before = sealed.REACHED.read_text() if sealed.REACHED.exists() else None
        try:
            Forgot('test_lock').run(result)
        finally:
            # This one was meant: it must not count against the test running it.
            if before is None:
                sealed.REACHED.unlink(missing_ok=True)
            else:
                sealed.REACHED.write_text(before)
        self.assertFalse(result.wasSuccessful())
        self.assertIn('omarchy-shell lock lock', result.errors[0][1])

    def test_the_run_has_no_way_to_the_desktop(self):
        for name in ('HOME', 'XDG_RUNTIME_DIR'):
            self.assertTrue(os.environ[name].startswith(str(sealed.ROOT)), name)
        for name in ('DBUS_SESSION_BUS_ADDRESS', 'DBUS_SYSTEM_BUS_ADDRESS'):
            self.assertTrue(os.environ[name].endswith('/no-bus'), name)
        self.assertNotIn('WAYLAND_DISPLAY', os.environ)
        self.assertIn(resource.getrlimit(resource.RLIMIT_CORE)[0], (0, 1))


if __name__ == '__main__':
    unittest.main()
