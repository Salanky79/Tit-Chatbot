"""Check the HTTP wiring after moving inline UI assets into static files."""

import re
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from app import app
from api.pages import static_url
import config as cfg


class FrontendAssetTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_chat_page_loads_its_styles_and_script(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('/static/css/chat.css', response.text)
        self.assertIn('/static/js/chat.js', response.text)
        picker = re.search(r'<input\b[^>]*\bid="fileInput"[^>]*>', response.text)[0]
        self.assertIn("multiple", picker)
        self.assertIn(".pdf,.docx,.txt,.md,.py,.csv,.jpg,.jpeg,.png,.webp", picker)
        self.assertIn('id="notificationButton"', response.text)
        self.assertLess(response.text.index('/static/js/notifications.js'), response.text.index('/static/js/chat.js'))
        self.assertIn('id="pluginsDialog"', response.text)
        self.assertLess(response.text.index('/static/js/plugins.js'), response.text.index('/static/js/chat.js'))
        # Keep classic-script initialization between the main UI and modal markup.
        self.assertLess(response.text.index('</main>'), response.text.index('/static/js/chat.js'))
        self.assertLess(response.text.index('/static/js/chat.js'), response.text.index('id="authModal"'))

    def test_assets_referenced_by_both_templates_are_served_with_correct_types(self):
        for page in ("/", "/admin"):
            with patch("app.get_current_user", return_value={"id": "admin", "role": "admin"}):
                response = self.client.get(page)
            self.assertEqual(response.status_code, 200)
            html = response.text
            paths = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
            self.assertEqual(len(paths), 7 if page == "/" else 4, page)
            for path in paths:
                with self.subTest(path=path):
                    self.assertRegex(path, r'\?v=\d+$')
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    mime = response.headers["content-type"]
                    self.assertIn("javascript" if urlsplit(path).path.endswith(".js") else "text/css", mime)
                    self.assertGreater(len(response.content), 100)

    def test_upload_progress_settings_are_passed_from_config_to_chat_script(self):
        with patch.object(cfg, "UPLOAD_PROGRESS_INTERVAL_MS", 700), \
                patch.object(cfg, "UPLOAD_PROGRESS_TIME_SECONDS", 60), \
                patch.dict(cfg.RAG_UPLOAD_STAGE_PERCENT, {"summarizing": 42}):
            response = self.client.get("/")
        settings = json.loads(re.search(r"data-upload-progress='([^']+)'", response.text)[1])
        self.assertEqual(settings["intervalMs"], 700)
        self.assertEqual(settings["timeSeconds"], 60)
        self.assertEqual(settings["stagePercent"]["summarizing"], 42)

    def test_updating_an_asset_changes_its_url_for_cached_browsers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = root / "static/js/chat.js"
            asset.parent.mkdir(parents=True)
            asset.write_text("old script", encoding="utf-8")
            with patch("api.pages.cfg.PROJECT_DIR", root):
                previous_url = static_url("js/chat.js")
                modified = asset.stat().st_mtime_ns + 1_000_000
                asset.write_text("updated script", encoding="utf-8")
                os.utime(asset, ns=(modified, modified))
                updated_url = static_url("js/chat.js")
                self.assertNotEqual(previous_url, updated_url)
                self.assertEqual(updated_url, static_url("js/chat.js"))

    def test_admin_page_still_requires_sign_in(self):
        response = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/")


if __name__ == "__main__":
    unittest.main()
