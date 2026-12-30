import os
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "desktop" / "shell" / "bin" / "omarchy-diag"


def _has_gnu_tools() -> bool:
    for tool in ("sed", "tar"):
        proc = subprocess.run([tool, "--version"], capture_output=True, text=True)
        if proc.returncode != 0 or "GNU" not in proc.stdout:
            return False
    return True


@unittest.skipUnless(
    sys.platform.startswith("linux") and _has_gnu_tools(),
    "omarchy-diag requires Linux GNU sed/tar",
)
class OmarchyDiagTests(unittest.TestCase):
    def test_script_executable_and_header_metadata(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK), "omarchy-diag must be executable")
        lines = SCRIPT.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "#!/bin/bash")
        self.assertEqual(lines[1], "")
        self.assertTrue(lines[2].startswith("# omarchy:summary="))
        self.assertTrue(lines[3].startswith("# omarchy:args="))

    def test_redacts_secrets_and_pii(self):
        sample = "\n".join([
            # Exact review cases
            'password = "hunter2"',
            '{"password": "hunter3", "apple_id_password":"x9"}',
            'wifi psk="MyWifiKey1"',
            "psk=SuperSecretWifiPass123",
            "Authorization: Basic dXNlcjpwYXNz",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
            "api_key=sk-abc123",
            "apikey=" + "sk" + "-xyz7890123456789",
            "apple-id-password hunter4",
            "Cookie: session=abc",
            "connect to 93.184.216.34 / 2001:db8::1",
            # Extended secret, JSON, token, and URL credential cases
            r'msg="{\"password\":\"escpass\",\"token\":\"esctok\",\"api_key\":\"esckey\"}"',
            "user[password]=bracketpass",
            "wep_key0=deadbeef01",
            'key_data="topsecretkeymaterial"',
            "connected with " + "tskey" + "-auth-k1234567890CNTRL-abcdef done",
            "standalone Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijkl",
            "standalone Basic dXNlcjpwYXNz",
            "standalone " + "ghp" + "_1234567890abcdefghij1234567890",
            "https://alice:topsecret99@example.com/private",
            "redis://:myRedisSecret@127.0.0.1:6379",
            # Hardware serials & Bluetooth/UPower MACs & friendly device names
            "ECID=0x0009194c04468426",
            "usb 1-1: SerialNumber: C02ZW123MD6R",
            "usb 1-2: SerialNumber: 00008110-001A2B3C4D5E001E",
            "bluetoothd[412]: /org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF: Profile connect failed",
            "upowerd[500]: /org/freedesktop/UPower/devices/headset_dev_11_22_33_44_55_66",
            "mac=aa:bb:cc:dd:ee:ff hyph=11-22-33-44-55-66 eui=aa:bb:cc:ff:fe:dd:ee:ff",
            "input: John's AirPods Pro (AVRCP) as /devices/virtual/input/input15",
            "BLUETOOTH HID Keyboard [Jane Doe's Magic Keyboard] on aa:bb:cc:dd:ee:ff",
            "usb 1-2: Product: John's iPhone",
            # Emails, IPs (IPv4/IPv6 boundary variants), SSIDs, hostnames, usernames
            "user=alice@example.com",
            "lan=192.168.1.132 tailscale=100.85.109.25 fe80::7440:cd71:c091:ba3a/64",
            "fullv6=2001:0db8:85a3:0000:0000:8a2e:0370:7334: Connection refused",
            "DHCP lease obtained: 93.184.216.34. Peer ::ffff:93.184.216.34.",
            "mapped=64:ff9b::192.0.2.33 bracketed=[2001:db8::2]:8770 src:fe80::1234",
            "Dec 29 12:34:56 my-ipad-box kernel: Trying to associate with SSID 'HomeWiFi5G'",
            'brcmfmac: wifi_ssid="OfficeGuest" connected',
            "systemd[1]: Hostname set to <other-private-host>.",
            "home=/home/carol/Documents media=/run/media/carol/usb Carol's tablet on my-ipad-box.local",
            # Safe diagnostic strings that MUST remain intact
            "mesa-dev 1:27.0.0.15.233734.g7827d3c15a9-1",
            "brcmfmac 0000:01:00.0: gpio-keys: failed to request irq -517 at 12:34:56",
            "pacman-key: error: keyring could not be initialized",
            "Bluetooth: hci0: Basic Rate setup failed (-110)",
            "crypto: sha256 digest mismatch on module load",
            'mesa: GLSL compile error: unexpected token ";" at line 14',
            "systemd[1]: Started serial-getty@ttyAMA0.service.",
            "of:pmgr@23b700000 probe deferred",
        ])
        env = os.environ.copy()
        env["OMARCHY_DIAG_HOST"] = "my-ipad-box.local"
        env["OMARCHY_DIAG_USER"] = "carol"

        proc = subprocess.run(
            ["bash", str(SCRIPT), "--redact-stdin"],
            input=sample,
            text=True,
            capture_output=True,
            check=True,
            env=env,
        )
        out = proc.stdout
        for forbidden in [
            "hunter2",
            "hunter3",
            "x9",
            "MyWifiKey1",
            "SuperSecretWifiPass123",
            "dXNlcjpwYXNz",
            "eyJhbGciOiJIUzI1NiJ9",
            "sk-abc123",
            "sk" + "-xyz7890123456789",
            "hunter4",
            "session=abc",
            "escpass",
            "esctok",
            "esckey",
            "bracketpass",
            "deadbeef01",
            "topsecretkeymaterial",
            "k1234567890CNTRL",
            "ghp" + "_1234567890abcdefghij1234567890",
            "topsecret99",
            "myRedisSecret",
            "0x0009194c04468426",
            "C02ZW123MD6R",
            "001A2B3C4D5E001E",
            "AA_BB_CC_DD_EE_FF",
            "11_22_33_44_55_66",
            "aa:bb:cc:dd:ee:ff",
            "11-22-33-44-55-66",
            "fe:dd:ee:ff",
            "John's AirPods Pro",
            "Jane Doe's Magic Keyboard",
            "John's iPhone",
            "alice@example.com",
            "93.184.216.34",
            "2001:db8::1",
            "192.168.1.132",
            "100.85.109.25",
            "fe80::7440:cd71:c091:ba3a",
            "2001:0db8:85a3:0000:0000:8a2e:0370:7334",
            "64:ff9b::192.0.2.33",
            "192.0.2.33",
            "2001:db8::2",
            "fe80::1234",
            "HomeWiFi5G",
            "OfficeGuest",
            "my-ipad-box",
            "other-private-host",
            "carol",
            "Carol",
        ]:
            self.assertNotIn(forbidden, out, f"Leaked {forbidden!r} in:\n{out}")

        # Positive redaction assertions (proves specific rules actually fired)
        for token in [
            "<REDACTED>",
            "<REDACTED_TOKEN>",
            "<REDACTED_SSID>",
            "<REDACTED_MAC>",
            "<REDACTED_EMAIL>",
            "<REDACTED_IP>",
            "<REDACTED_HOST>",
            "<REDACTED_USER>",
            "<REDACTED_DEVICE>",
        ]:
            self.assertIn(token, out)

        # Safe diagnostic lines MUST remain intact
        for safe in [
            "1:27.0.0.15.233734",
            "0000:01:00.0",
            "gpio-keys: failed to request irq -517 at 12:34:56",
            "pacman-key: error: keyring could not be initialized",
            "Bluetooth: hci0: Basic Rate setup failed (-110)",
            "crypto: sha256 digest mismatch on module load",
            'unexpected token ";" at line 14',
            "serial-getty@ttyAMA0.service",
            "of:pmgr@23b700000 probe deferred",
        ]:
            self.assertIn(safe, out, f"False positive destroyed {safe!r} in:\n{out}")

    def test_redacts_non_utf8_bytes_and_sudo_user(self):
        env = os.environ.copy()
        env.pop("OMARCHY_DIAG_USER", None)
        env["SUDO_USER"] = "realuser"
        raw_in = b"password=secret\xfftrailing123\nrealuser logged in\n"
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--redact-stdin"],
            input=raw_in,
            capture_output=True,
            check=True,
            env=env,
        )
        self.assertNotIn(b"trailing123", proc.stdout)
        self.assertNotIn(b"realuser", proc.stdout)
        self.assertIn(b"<REDACTED>", proc.stdout)
        self.assertIn(b"<REDACTED_USER>", proc.stdout)

    def test_cli_validation_and_symlink_protection(self):
        # Missing --out argument must exit 2 with error message
        proc = subprocess.run(["bash", str(SCRIPT), "--out"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--out", proc.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.txt"
            target.write_text("keep", encoding="utf-8")
            link = Path(tmp) / "out.tar.gz"
            link.symlink_to(target)
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--out", str(link)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_creates_0600_tar_gz_bundle_and_allowlists_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            jlog = tmp_path / "jargs.txt"
            jctl = stub_bin / "journalctl"
            jctl.write_text(
                f"#!/bin/bash\nprintf '%s\\n' \"$*\" >> {str(jlog)!r}\n"
                "echo '2026-12-29T08:15:00-0600 old-hostname systemd-udevd[1]: ok'\n"
                "echo 'Dec  9 08:15:00 other-hostname upowerd[2]: ok'\n",
                encoding="utf-8",
            )
            jctl.chmod(0o755)

            # Pre-create a 0644 file to verify atomic replacement produces 0600
            out_path = tmp_path / "diag:colon.tar.gz"
            out_path.write_bytes(b"stale")
            out_path.chmod(0o644)

            env = os.environ.copy()
            env["PATH"] = f"{stub_bin}:{env.get('PATH', '')}"
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--out", str(out_path), "--stdout-summary"],
                text=True,
                capture_output=True,
                check=True,
                env=env,
            )
            self.assertTrue(out_path.is_file())
            self.assertEqual(stat.S_IMODE(out_path.stat().st_mode), 0o600)
            self.assertIn("### Omarchy A Diagnostic Summary", proc.stdout)

            # Verify journalctl was called ONLY with allowlisted units
            jargs = jlog.read_text(encoding="utf-8")
            self.assertIn("-u systemd-udevd.service", jargs)
            self.assertIn("-u omarchy-powerd.service", jargs)
            self.assertNotIn("NetworkManager", jargs)
            self.assertNotIn("orchard-ssh", jargs)

            with tarfile.open(out_path, "r:gz") as tf:
                names = [Path(m.name).name for m in tf.getmembers() if m.isfile()]
                self.assertIn("summary.md", names)
                self.assertIn("hardware.txt", names)
                self.assertIn("dmesg.txt", names)
                self.assertIn("journal-warnings.txt", names)
                self.assertNotIn("shell-logs.txt", names)
                for m in tf.getmembers():
                    self.assertEqual(m.uname, "")
                    self.assertEqual(m.gname, "")
                    self.assertEqual(m.uid, 0)
                    self.assertEqual(m.gid, 0)

                hw_member = next(m for m in tf.getmembers() if Path(m.name).name == "hardware.txt")
                hw_text = tf.extractfile(hw_member).read().decode("utf-8", errors="replace")
                hostname = socket.gethostname()
                if hostname and len(hostname) >= 2 and hostname != "localhost":
                    self.assertNotIn(hostname, hw_text)

                jw_member = next(m for m in tf.getmembers() if Path(m.name).name == "journal-warnings.txt")
                jw_text = tf.extractfile(jw_member).read().decode("utf-8", errors="replace")
                self.assertNotIn("old-hostname", jw_text)
                self.assertNotIn("other-hostname", jw_text)
                self.assertIn("<REDACTED_HOST>", jw_text)

    def test_default_tmp_output_is_0600_and_unpredictable(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["TMPDIR"] = tmp
            p1 = subprocess.run(
                ["bash", str(SCRIPT)],
                text=True,
                capture_output=True,
                check=True,
                env=env,
            )
            p2 = subprocess.run(
                ["bash", str(SCRIPT)],
                text=True,
                capture_output=True,
                check=True,
                env=env,
            )
            f1 = Path(p1.stdout.splitlines()[0].split(": ", 1)[1].strip())
            f2 = Path(p2.stdout.splitlines()[0].split(": ", 1)[1].strip())
            self.assertNotEqual(f1, f2)
            self.assertEqual(stat.S_IMODE(f1.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(f2.stat().st_mode), 0o600)
            if shutil.which("zstd"):
                self.assertTrue(f1.name.endswith(".tar.zst"))


if __name__ == "__main__":
    unittest.main()
