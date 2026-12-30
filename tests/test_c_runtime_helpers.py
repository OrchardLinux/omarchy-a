"""Unit tests for the C runtime helpers replacing Python scripts."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
CONFIG = PROJECT / "desktop/configuration"


class CRuntimeHelpersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bin_dir = Path(cls.tmp.name) / "bin"
        cls.bin_dir.mkdir()
        targets = {
            "omarchy-desktop-ready": "desktop-ready.c",
            "omarchy-rotation-lock": "rotation-lock.c",
            "omarchy-launcher-recent-files": "launcher-recent-files.c",
            "omarchy-wallpaper-etc2": "wallpaper-etc2.c etc2/u_format_etc2_enc.c",
            "omarchy-render-labwc-theme": "render-labwc-theme.c",
            "omarchy-render-labwc-buttons": "render-labwc-buttons.c",
        }
        cls.bins = {}
        for name, src in targets.items():
            out = cls.bin_dir / name
            res = subprocess.run(
                ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-std=c99",
                 "-I", str(CONFIG / "etc2"), *(str(CONFIG / file) for file in src.split()), "-o", str(out)],
                capture_output=True, text=True,
            )
            if res.returncode != 0:
                raise RuntimeError(f"Failed to compile {src}:\n{res.stderr}")
            cls.bins[name] = str(out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_wallpaper_etc2_writes_a_ktx_texture(self):
        def encode(ppm):
            return subprocess.run([self.bins["omarchy-wallpaper-etc2"]], input=ppm, capture_output=True, timeout=10)

        run = encode(b"P6\n# a comment\n6 5\n255\n" + bytes((255, 0, 0)) * 30)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout[:12], b"\xabKTX 11\xbb\r\n\x1a\n")
        header = struct.unpack("<14I", run.stdout[12:68])
        self.assertEqual(header[4:8], (0x9274, 0x1907, 6, 5))
        # Two by two blocks of 8 bytes, the edge blocks padded.
        self.assertEqual(header[13], 32)
        self.assertEqual(len(run.stdout), 68 + 32)
        self.assertEqual(len({run.stdout[i:i + 8] for i in range(68, 100, 8)}), 1)

        for bad in (b"", b"P5\n4 4\n255\n" + bytes(16), b"P6\n4 4\n65535\n" + bytes(96),
                    b"P6\n0 4\n255\n", b"P6\n9000 4\n255\n", b"P6\n4 4\n255\n" + bytes(47)):
            self.assertNotEqual(encode(bad).returncode, 0, bad[:16])

    def test_rotation_lock_lifecycle(self):
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "XDG_CONFIG_HOME": td}
            exe = self.bins["omarchy-rotation-lock"]

            r = subprocess.run([exe], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), {"locked": False})

            r = subprocess.run([exe, "on"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), {"locked": True})
            self.assertTrue((Path(td) / "omarchy/rotation-lock").exists())

            r = subprocess.run([exe, "status"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), {"locked": True})

            r = subprocess.run([exe, "off"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), {"locked": False})
            self.assertFalse((Path(td) / "omarchy/rotation-lock").exists())

            r = subprocess.run([exe, "bogus"], env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)

    def test_launcher_recent_files(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            home = tdp / "home"
            docs = home / "Documents"
            docs.mkdir(parents=True)
            f1 = docs / "hello world.txt"
            f2 = docs / "report&notes.pdf"
            f1.write_text("hi")
            f2.write_text("pdf")

            data = tdp / "share"
            data.mkdir()
            xbel = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<xbel version="1.0" xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">\n'
                f'  <bookmark href="file://{docs}/hello%20world.txt" added="2026-12-01T10:00:00Z" modified="2026-12-01T10:00:00Z" visited="2026-12-01T10:00:00Z">\n'
                '    <info><metadata><mime:mime-type type="text/plain"/></metadata></info>\n'
                '  </bookmark>\n'
                f'  <bookmark href="file://{docs}/report&amp;notes.pdf" added="2026-12-05T12:00:00Z" modified="2026-12-06T12:00:00Z" visited="2026-12-05T12:00:00Z">\n'
                '    <info><metadata><mime:mime-type type="application/pdf"/></metadata></info>\n'
                '  </bookmark>\n'
                '  <bookmark href="file:///nonexistent/missing.txt" added="2026-12-06T13:00:00Z"/>\n'
                '</xbel>\n'
            )
            (data / "recently-used.xbel").write_text(xbel)

            env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(data)}
            r = subprocess.run([self.bins["omarchy-launcher-recent-files"], "5"],
                               env=env, capture_output=True, text=True, check=True)
            rows = json.loads(r.stdout)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["name"], "report&notes.pdf")
            self.assertEqual(rows[0]["folder"], "~/Documents")
            self.assertEqual(rows[1]["name"], "hello world.txt")
            self.assertGreater(rows[0]["time"], rows[1]["time"])
            # Full precision, as the Python helper printed it.
            self.assertEqual(rows[0]["time"], 1796558400)
            self.assertEqual(rows[1]["time"], 1796119200)

    def recent_with_xdg_mime(self, script):
        """Run the recent list with a stand-in xdg-mime first on PATH."""
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tdp = Path(td.name)
        home = tdp / "home"
        home.mkdir()
        (home / "a.txt").write_text("a")
        data = tdp / "share"
        data.mkdir()
        (data / "recently-used.xbel").write_text(
            '<xbel xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">'
            f'<bookmark href="file://{home}/a.txt" added="2026-12-01T10:00:00.25Z">'
            '<info><metadata><mime:mime-type type="text/plain"/></metadata></info></bookmark></xbel>')
        bin_dir = tdp / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "xdg-mime"
        fake.write_text("#!/bin/sh\n" + script)
        fake.chmod(0o755)
        env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(data),
               "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
        start = time.monotonic()
        r = subprocess.run([self.bins["omarchy-launcher-recent-files"]], env=env,
                           capture_output=True, text=True, check=True, timeout=20)
        return json.loads(r.stdout), time.monotonic() - start

    def test_launcher_recent_files_names_the_default_app(self):
        rows, _ = self.recent_with_xdg_mime('[ "$3" = text/plain ] && echo org.example.Editor.desktop\n')
        self.assertEqual(rows[0]["app"], "org.example.Editor.desktop")
        self.assertEqual(rows[0]["time"], 1796119200.25)

    def test_launcher_recent_files_gives_up_on_a_hung_xdg_mime(self):
        # Like the Python helper: 3 s, then no app, and the list still comes.
        rows, took = self.recent_with_xdg_mime("echo partial; exec sleep 30\n")
        self.assertEqual(rows[0]["app"], "")
        self.assertLess(took, 10)

    def test_render_labwc_theme_and_buttons(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            tdir = tdp / "jade-horse"
            tdir.mkdir()
            colors = tdir / "colors.toml"
            shell = tdir / "shell.toml"
            colors.write_text(
                'background = "#112233"\n'
                'dark_background = "#0a111a"\n'
                'lighter_background = "#223344"\n'
                'foreground = "#ddeeff"\n'
                'dark_foreground = "#8899aa"\n'
                'selection = "#334455"\n'
                'accent = "#44aa88"\n'
                'yellow = "#e0af68"\n'
            )
            shell.write_text('[hyprland]\nactive-border = "rgba(44aa88ff) rgba(112233ff) 45deg"\n')

            r = subprocess.run([self.bins["omarchy-render-labwc-theme"], str(colors), str(shell)],
                               capture_output=True, text=True, check=True)
            self.assertIn("Generated from Omarchy jade-horse colors.toml and shell.toml.", r.stdout)
            self.assertIn("window.active.border.color: #44aa88\n", r.stdout)
            self.assertIn("window.button.hover.bg.color: #44aa8833\n", r.stdout)
            self.assertIn("overview.attention.color: #e0af68\n", r.stdout)

            # A gradient is no colour: the border stays the accent, as the Python renderer had it.
            shell.write_text('[hyprland]\nactive-border = "rgba(33ccffee) rgba(00ff99ee) 45deg"\n')
            r = subprocess.run([self.bins["omarchy-render-labwc-theme"], str(colors), str(shell)],
                               capture_output=True, text=True, check=True)
            self.assertIn("window.active.border.color: #44aa88\n", r.stdout)
            shell.write_text('[hyprland]\nactive-border = "#a1b2c3d4"\n')
            r = subprocess.run([self.bins["omarchy-render-labwc-theme"], str(colors), str(shell)],
                               capture_output=True, text=True, check=True)
            self.assertIn("window.active.border.color: #a1b2c3\n", r.stdout)

            out_dir = tdp / "labwc"
            out_dir.mkdir()
            stale_hover = out_dir / "close_hover-active.svg"
            stale_hover.write_text("stale")
            subprocess.run([self.bins["omarchy-render-labwc-buttons"], str(colors), str(out_dir)],
                           capture_output=True, text=True, check=True)
            self.assertFalse(stale_hover.exists())
            close_svg = (out_dir / "close-active.svg").read_text()
            self.assertIn('stroke="#ddeeff"', close_svg)
            self.assertIn('M9 9L15 15M15 9L9 15', close_svg)
            self.assertEqual(len(list(out_dir.glob("*.svg"))), 8)

    def test_desktop_ready_rejects_non_tablet_user(self):
        r = subprocess.run([self.bins["omarchy-desktop-ready"]],
                           capture_output=True, text=True)
        # Running as developer user (not 'tablet') must refuse cleanly.
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("tablet", r.stderr)


if __name__ == "__main__":
    unittest.main()
