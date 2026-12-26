import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "desktop" / "shell" / "bin" / "omarchy-diag"


class OmarchyDiagTests(unittest.TestCase):
    def test_redacts_secrets_and_pii(self):
        sample = "\n".join([
            "psk=SuperSecretWifiPass123",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
            "token=ghp_1234567890abcdefghij1234567890",
            "ECID=0x0009194c04468426",
            "mac=aa:bb:cc:dd:ee:ff",
            "user=alice@example.com",
            "lan=192.168.1.132 tailscale=100.85.109.25 usb=172.16.42.1",
        ])
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--redact-stdin"],
            input=sample,
            text=True,
            capture_output=True,
            check=True,
        )
        out = proc.stdout
        for forbidden in [
            "SuperSecretWifiPass123",
            "eyJhbGciOiJIUzI1NiJ9",
            "ghp_1234567890abcdefghij1234567890",
            "0x0009194c04468426",
            "aa:bb:cc:dd:ee:ff",
            "alice@example.com",
            "192.168.1.132",
            "100.85.109.25",
        ]:
            self.assertNotIn(forbidden, out)
        # USB gadget link-local IP is safe and useful for troubleshooting
        self.assertIn("172.16.42.1", out)

    def test_creates_tar_gz_bundle_with_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "diag.tar.gz"
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--out", str(out_path), "--stdout-summary"],
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertTrue(out_path.is_file())
            self.assertIn("### Omarchy A Diagnostic Summary", proc.stdout)
            with tarfile.open(out_path, "r:gz") as tf:
                names = [Path(m.name).name for m in tf.getmembers() if m.isfile()]
                self.assertIn("summary.md", names)
                self.assertIn("hardware.txt", names)
                self.assertIn("dmesg.txt", names)


if __name__ == "__main__":
    unittest.main()
