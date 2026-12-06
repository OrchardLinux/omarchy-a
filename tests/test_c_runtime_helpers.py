"""Unit tests for the C runtime helpers replacing Python scripts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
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
            "omarchy-render-labwc-theme": "render-labwc-theme.c",
            "omarchy-render-labwc-buttons": "render-labwc-buttons.c",
        }
        cls.bins = {}
        for name, src in targets.items():
            out = cls.bin_dir / name
            res = subprocess.run(
                ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-std=c99",
                 str(CONFIG / src), "-o", str(out)],
                capture_output=True, text=True,
            )
            if res.returncode != 0:
                raise RuntimeError(f"Failed to compile {src}:\n{res.stderr}")
            cls.bins[name] = str(out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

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
