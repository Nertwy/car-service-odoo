from odoo.tests import BaseCase, tagged

from ..services import IncomingMessage, build_payload, click_to_chat_link, start_link


@tagged("post_install", "-at_install")
class TestTelegramHelpers(BaseCase):
    def test_start_link_carries_the_code(self) -> None:
        self.assertEqual(start_link("my_bot", "abc123"), "https://t.me/my_bot?start=abc123")

    def test_start_code_is_read_only_from_a_start_command(self) -> None:
        cases = {"/start abc123": "abc123", "  /start  abc123 ": "abc123", "/start": "", "abc123": "", "": ""}

        for text, expected in cases.items():
            with self.subTest(text=text):
                message = IncomingMessage(chat_id="1", username="user", text=text)

                self.assertEqual(message.start_code, expected)


@tagged("post_install", "-at_install")
class TestWhatsAppHelpers(BaseCase):
    def test_click_to_chat_link_quotes_the_text(self) -> None:
        self.assertEqual(click_to_chat_link("380501112233", "Hi there"), "https://wa.me/380501112233?text=Hi%20there")

    def test_payload_without_a_template_is_plain_text(self) -> None:
        payload = build_payload("380501112233", "Hello")

        self.assertEqual(payload["type"], "text")
        self.assertEqual(payload["text"], {"body": "Hello"})

    def test_payload_with_a_template_carries_the_variables(self) -> None:
        payload = build_payload("380501112233", "Hello", template="tpl", variables=["Car", "2026-01-01"])

        parameters = payload["template"]["components"][0]["parameters"]

        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["template"]["name"], "tpl")
        self.assertEqual([p["text"] for p in parameters], ["Car", "2026-01-01"])

    def test_template_language_defaults_to_ukrainian(self) -> None:
        payload = build_payload("380501112233", "Hello", template="tpl")

        self.assertEqual(payload["template"]["language"]["code"], "uk")
