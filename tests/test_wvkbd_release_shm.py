"""wvkbd releases wl_shm draw buffers, PangoLayout, and popup viewport on hide()."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'desktop/keyboard/wvkbd-0.20.patch'


class WvkbdReleaseShmTests(unittest.TestCase):
    def test_patch_releases_buffers_and_leaked_objects_on_hide(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertIn('void drwsurf_release_buffers(struct drwsurf *ds);', text)
        self.assertIn('munmap(db->pool_data, db->size);', text)
        self.assertIn('wl_buffer_destroy(db->buf);', text)
        self.assertIn('g_object_unref(drwbuf->layout);', text)
        self.assertIn('wp_viewport_destroy(popup_draw_surf_viewport);', text)
        self.assertIn('drwsurf_release_buffers(&popup_draw_surf);', text)
        self.assertIn('drwsurf_release_buffers(&draw_surf);', text)


if __name__ == '__main__':
    unittest.main()
