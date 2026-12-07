"""desktop/configuration/powerctl.c: native C omarchy-powerctl client tests."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/powerctl.c'


@unittest.skipUnless(shutil.which('cc'), 'C compiler needed to test powerctl.c')
class PowerctlBinary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.binary = Path(cls._tmp.name) / 'omarchy-powerctl'
        subprocess.run(
            ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), '-o', str(cls.binary)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_against_reply(self, verb: str, reply: bytes):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = Path(tmp) / 'powerd.sock'
            received = []
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(1)

            def serve():
                conn, _ = srv.accept()
                with conn:
                    received.append(conn.recv(256))
                    conn.sendall(reply)
                srv.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            env = dict(os.environ, OMARCHY_POWERD_SOCK=str(sock_path))
            res = subprocess.run([str(self.binary), verb], env=env, capture_output=True, text=True, timeout=5)
            t.join(timeout=5)
            return res, received

    def test_ok_dark_and_unknown_exit_codes(self):
        res, rec = self.run_against_reply('input', b'ok\n')
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout, 'ok\n')
        self.assertEqual(rec, [b'input\n'])

        res, rec = self.run_against_reply('input', b'dark\n')
        self.assertEqual(res.returncode, 3)
        self.assertEqual(res.stdout, 'dark\n')
        self.assertEqual(rec, [b'input\n'])

        res, rec = self.run_against_reply('bogus', b'unknown\n')
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stdout, 'unknown\n')
        self.assertEqual(rec, [b'bogus\n'])

    def test_missing_arg_and_missing_socket_return_1(self):
        res = subprocess.run([str(self.binary)], capture_output=True, text=True, timeout=5)
        self.assertEqual(res.returncode, 1)
        self.assertIn('omarchy-powerctl:', res.stderr)

        env = dict(os.environ, OMARCHY_POWERD_SOCK='/tmp/nonexistent-omarchy-powerd-test.sock')
        res = subprocess.run([str(self.binary), 'status'], env=env, capture_output=True, text=True, timeout=5)
        self.assertEqual(res.returncode, 1)
        self.assertIn('omarchy-powerctl:', res.stderr)


if __name__ == '__main__':
    unittest.main()
