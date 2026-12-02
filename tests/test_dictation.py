"""omarchy-dictation: record, send to an OpenAI-compatible transcription API, type the text.

The provider is a local HTTP server; pw-record, ffmpeg, the typing tool, the
notifications and the keyboard's redraw are stand-ins that log what they get.
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-dictation'

FAKES = {
    # Writes a recording and runs until it is interrupted, like pw-record. In
    # Python: a background job of a script starts with SIGINT ignored, which
    # bash cannot undo and a program (pw-record, Python) can.
    'pw-record': '#!/usr/bin/env python3\nimport signal, sys, time\n'
                 'open(sys.argv[-1], "wb").write(b"RIFFfakeWAVEdata")\n'
                 'signal.signal(signal.SIGINT, lambda *a: sys.exit(0))\n'
                 'signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n'
                 'while True:\n    time.sleep(0.02)\n',
    # Copies its input to its output: the level filter leaves it as it is.
    'ffmpeg': '#!/bin/bash\nwhile (( $# > 1 )); do [[ $1 == -i ]] && in=$2; shift; done\ncp "$in" "$1"\n',
    'omarchy-notification-send': '#!/bin/bash\nprintf "%s\\n" "$*" >> "$LOG/notifications"\n',
    'omarchy-keyboard': '#!/bin/bash\nprintf "%s\\n" "$*" >> "$LOG/keyboard"\n',
    'type': '#!/bin/bash\nprintf "%s" "${@: -1}" >> "$LOG/typed"\n',
}


class Provider(BaseHTTPRequestHandler):
    reply = (200, {'text': ' Hello from the iPad. '})
    requests = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        Provider.requests.append({'path': self.path, 'auth': self.headers.get('Authorization'), 'body': body})
        status, payload = Provider.reply
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which('bash') and shutil.which('curl') and shutil.which('jq'),
                     'bash, curl and jq are required')
class DictationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.log = root / 'log'
        self.run_dir = root / 'run'
        self.config_home = root / 'config'
        bin_dir = root / 'bin'
        for d in (self.log, self.run_dir, self.config_home / 'omarchy', bin_dir):
            d.mkdir(parents=True)
        for name, text in FAKES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.server = HTTPServer(('127.0.0.1', 0), Provider)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        Provider.requests = []
        Provider.reply = (200, {'text': ' Hello from the iPad. '})
        self.url = 'http://127.0.0.1:%d/v1/audio/transcriptions' % self.server.server_port
        self.env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'LOG': str(self.log),
                    'XDG_RUNTIME_DIR': str(self.run_dir), 'XDG_CONFIG_HOME': str(self.config_home),
                    'OMARCHY_WTYPE': str(bin_dir / 'type')}
        self.env.pop('OMARCHY_DICTATION_CONFIG', None)
        self.addCleanup(self.dictate, 'cancel')

    def configure(self, text, mode=0o600):
        path = self.config_home / 'omarchy/dictation.conf'
        path.write_text(text)
        path.chmod(mode)

    def dictate(self, *args, env=None):
        return subprocess.run(['bash', str(SCRIPT), *args], env=env or self.env,
                              capture_output=True, text=True, timeout=30)

    def logged(self, name):
        path = self.log / name
        return path.read_text() if path.exists() else ''

    def recording(self):
        return (self.run_dir / 'omarchy-dictation/recording').exists()

    def test_nothing_is_recorded_before_a_provider_is_set_up(self):
        self.dictate()
        self.assertIn('Dictation is not set up', self.logged('notifications'))
        self.assertFalse(self.recording())
        self.assertFalse((self.run_dir / 'omarchy-dictation/recorder.pid').exists())

    def test_two_presses_record_send_and_type_the_text(self):
        self.configure(f'# DeepInfra\nurl = {self.url}\nmodel = "some/model"\napi_key = secret-key\n')
        self.dictate()
        self.assertTrue(self.recording())
        self.dictate()
        self.assertFalse(self.recording())
        self.assertEqual(self.logged('typed'), 'Hello from the iPad. ')
        request, = Provider.requests
        self.assertEqual(request['path'], '/v1/audio/transcriptions')
        self.assertEqual(request['auth'], 'Bearer secret-key')
        self.assertIn(b'name="model"\r\n\r\nsome/model\r\n', request['body'])
        self.assertIn(b'RIFFfakeWAVEdata', request['body'])
        self.assertNotIn(b'name="language"', request['body'])
        # The key comes and goes with the recording; nothing is left behind.
        self.assertEqual(self.logged('keyboard').split(), ['redraw', 'redraw'])
        self.assertEqual(sorted(p.name for p in (self.run_dir / 'omarchy-dictation').iterdir()), [])
        self.assertEqual(self.logged('notifications'), '')

    def test_a_key_others_can_read_is_refused(self):
        self.configure(f'url={self.url}\nmodel=m\napi_key=secret-key\n', mode=0o644)
        self.dictate()
        self.assertIn('chmod 600', self.logged('notifications'))
        self.assertFalse(self.recording())

    def test_the_providers_error_is_shown(self):
        Provider.reply = (401, {'error': {'message': 'Invalid API key'}})
        self.configure(f'url={self.url}\nmodel=m\napi_key=wrong\n')
        self.dictate()
        self.dictate()
        self.assertIn('Dictation failed Invalid API key', self.logged('notifications'))
        self.assertEqual(self.logged('typed'), '')
        self.assertFalse((self.run_dir / 'omarchy-dictation/busy').exists())

    def test_a_key_from_the_environment_and_a_language(self):
        self.configure(f'url={self.url}\nmodel=m\napi_key_env=MY_STT_KEY\nlanguage=en\n', mode=0o644)
        env = {**self.env, 'MY_STT_KEY': 'from-env'}
        self.dictate(env=env)
        self.dictate(env=env)
        request, = Provider.requests
        self.assertEqual(request['auth'], 'Bearer from-env')
        self.assertIn(b'name="language"\r\n\r\nen\r\n', request['body'])
        self.assertEqual(self.logged('typed'), 'Hello from the iPad. ')

    def test_a_server_without_a_key(self):
        # A self-hosted server (whisper.cpp) needs no key and gets no header.
        self.configure(f'url={self.url}\nmodel=whisper-1\n', mode=0o644)
        self.dictate()
        self.dictate()
        request, = Provider.requests
        self.assertIsNone(request['auth'])

    def test_cancel_drops_the_recording(self):
        self.configure(f'url={self.url}\nmodel=m\napi_key=k\n')
        self.dictate()
        self.assertTrue(self.recording())
        self.dictate('cancel')
        self.assertFalse(self.recording())
        self.assertEqual(Provider.requests, [])
        self.assertEqual(self.logged('typed'), '')


if __name__ == '__main__':
    unittest.main()
