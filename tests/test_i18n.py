import json
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from services.notifications import email_service
from services.localization import i18n


class InterfaceLanguageTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_default_explicit_choice_and_browser_preference(self):
        preference = {"Accept-Language": "fr, vi-VN;q=0.3, en-US;q=0.8"}
        self.assertEqual(self.client.get("/", headers=preference).headers["content-language"], "vi")

        for choice, expected in (("auto", "en"), ("vi", "vi"), ("en", "en")):
            with self.subTest(choice=choice):
                response = self.client.post("/api/ui-language", data={"locale": choice})
                self.assertEqual(response.status_code, 204)
                self.assertIn("httponly", response.headers["set-cookie"].lower())
                page = self.client.get("/", headers=preference)
                self.assertEqual(page.headers["content-language"], expected)
                self.assertIn(f'<html lang="{expected}">', page.text)
                self.assertRegex(page.text, rf'aria-checked="true" data-language-value="{choice}"')

        self.assertEqual(self.client.post("/api/ui-language", data={"locale": "../en"}).status_code, 400)
        self.assertEqual(self.client.get("/").headers["content-language"], "en")
        self.assertEqual(i18n.resolve_ui_locale("auto", "es, en;q=0"), "vi")

    def test_project_labels_and_client_messages_use_the_catalog(self):
        vietnamese = self.client.get("/")
        self.assertIn("Dùng chat gần đây, tài liệu và bộ nhớ của Project.", vietnamese.text)
        self.assertNotIn('id="projectSettingsMemoryMode"', vietnamese.text)
        encoded = re.search(r'id="i18n-messages">(.+?)</script>', vietnamese.text)[1]
        browser = json.loads(encoded)
        self.assertEqual(browser["Sign in"], "Đăng nhập")
        self.assertEqual(browser["No pending invitations."], "Không có lời mời đang chờ.")
        self.assertEqual(browser["Notifications: %(count)s pending invitations"], "Thông báo: %(count)s lời mời đang chờ")
        self.assertEqual(browser["Download image"], "Tải ảnh xuống")
        self.assertEqual(browser["Summarizing document"], "Đang tóm tắt tài liệu")
        self.assertEqual(browser["Document saved; summary incomplete"], "Đã lưu tài liệu, tóm tắt chưa hoàn tất")
        self.assertEqual(browser["Updated the role for %(name)s."], "Đã cập nhật quyền của %(name)s.")
        self.assertNotIn("Your Tit Chatbot verification code is: %(code)s", browser)

        self.client.post("/api/ui-language", data={"locale": "en"})
        english = self.client.get("/")
        self.assertIn("Use recent chats, documents, and memory from this project.", english.text)
        self.assertNotIn('name="memory_mode"', english.text)

    def test_admin_page_uses_the_same_language_choice(self):
        self.client.post("/api/ui-language", data={"locale": "en"})
        with patch("app.get_current_user", return_value={"role": "admin"}):
            response = self.client.get("/admin")
        self.assertEqual(response.headers["content-language"], "en")
        self.assertIn("Tit Chatbot administration", response.text)
        self.assertIn('id="i18n-messages"', response.text)

    def test_parallel_requests_keep_languages_separate(self):
        def render(locale):
            client = TestClient(app)
            try:
                response = client.get("/", headers={"Cookie": f"tit_locale={locale}"})
                return response.headers["content-language"], response.text
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(render, ("vi", "en")))
        self.assertEqual([locale for locale, _ in results], ["vi", "en"])
        self.assertIn("Dùng chat gần đây, tài liệu và bộ nhớ của Project.", results[0][1])
        self.assertIn("Use recent chats, documents, and memory from this project.", results[1][1])

    def test_project_api_uses_the_ui_language(self):
        path = "/api/projects/invitations/preview"
        with patch("api.projects.get_current_user", return_value=None):
            vietnamese = self.client.post(path, json={"token": "demo"})
            self.client.post("/api/ui-language", data={"locale": "en"})
            english = self.client.post(path, json={"token": "demo"})

        self.assertEqual(vietnamese.status_code, english.status_code)
        self.assertEqual(vietnamese.json()["error"], "Vui lòng đăng nhập.")
        self.assertEqual(english.json()["error"], "Sign-in required.")

    def test_sse_localizes_system_error_with_a_separate_chat_language(self):
        from services.localization.language import get_current_language

        seen = []

        class FailingAgent:
            def stream(self, inputs, *, config, stream_mode):
                seen.append((get_current_language(), inputs["messages"][0].content))
                raise RuntimeError("Provider unavailable")

        with (
            patch("app.get_current_user", return_value=None),
            patch("app.get_conversation", return_value=None),
            patch("app.get_agent", return_value=FailingAgent()),
            patch("app.create_or_update_conversation"),
            patch("app.save_chat_message"),
            self.assertLogs("app", level="ERROR"),
        ):
            self.client.post("/api/ui-language", data={"locale": "en"})
            response = self.client.post(
                "/api/chat/stream", json={"message": "Xin chào"}, headers={"X-Language": "vi"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("The chat response could not be completed.", response.text)
        self.assertEqual(seen, [("vi", "Xin chào")])

    def test_verification_email_uses_request_language(self):
        self.client.post("/api/ui-language", data={"locale": "en"})
        with (
            patch("app.create_user", return_value={"email": "guest@example.com"}),
            patch("api.dependencies.start_challenge", return_value=("challenge", "123456")),
            patch.object(email_service, "_send_message") as deliver,
        ):
            response = self.client.post("/api/auth/signup", json={})
        self.assertEqual(response.status_code, 202)
        message = deliver.call_args.args[0]
        self.assertIn("Verification code", str(message["Subject"]))
        self.assertIn("123456", message.get_body(("plain",)).get_content())
        self.assertIn('<html lang="en">', message.get_body(("html",)).get_content())
