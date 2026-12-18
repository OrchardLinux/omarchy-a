"""omarchy-a-small-ram: the generated units."""
from pathlib import Path
import unittest

GENERATOR = Path(__file__).resolve().parents[1] / 'system/overlay/usr/lib/systemd/system-generators/omarchy-a-small-ram'


class LruMinTtl(unittest.TestCase):
    def test_the_oneshot_stays_active_so_sysinit_jobs_do_not_start_it_again(self):
        # sysinit.target wants it; an inactive oneshot is started again for every
        # job queued before sysinit is reached, until the start limit refuses it.
        unit = GENERATOR.read_text().split("omarchy-a-lru-min-ttl.service\" << 'UNIT'", 1)[1].split('\nUNIT\n', 1)[0]
        service = unit.split('[Service]', 1)[1]
        self.assertIn('Type=oneshot', service)
        self.assertIn('RemainAfterExit=yes', service)


if __name__ == '__main__':
    unittest.main()
