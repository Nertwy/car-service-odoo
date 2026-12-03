from odoo.exceptions import UserError
from odoo.tests import tagged

from ..services import NotificationService
from .common import CarServiceCase


@tagged("post_install", "-at_install")
class TestTelegramLink(CarServiceCase):
    def test_link_is_created_from_the_bot_name(self) -> None:
        self._enable_telegram()

        self.owner.action_create_telegram_link()

        code = self.owner.telegram_link_code

        self.assertTrue(code)
        self.assertEqual(self.owner.telegram_link, f"https://t.me/my_service_bot?start={code}")

    def test_link_needs_a_bot_token(self) -> None:
        self._enable_telegram("")

        with self.assertRaises(UserError):
            self.owner.action_create_telegram_link()

    def test_link_fails_clearly_when_telegram_refuses_the_token(self) -> None:
        self._enable_telegram()
        self.api.refuse = True

        with self.assertRaises(UserError):
            self.owner.action_create_telegram_link()

        self.assertFalse(self.owner.telegram_link_code)


@tagged("post_install", "-at_install")
class TestTelegramChatBinding(CarServiceCase):
    def setUp(self) -> None:
        super().setUp()
        self._enable_telegram()

    def _link(self) -> int:
        return NotificationService(self.env).link_telegram_chats(self.owner)

    def test_start_with_the_code_connects_the_chat_without_a_username(self) -> None:
        self.owner.write({"telegram_link_code": "abc123", "telegram_link": "https://t.me/b?start=abc123"})
        self.api.add_update("anyone_at_all", 777, text="/start abc123")

        self.env["car.reminder.service"]._cron_link_telegram()

        self.assertEqual(self.owner.telegram_chat_id, "777")
        self.assertFalse(self.owner.telegram_link_code)
        self.assertFalse(self.owner.telegram_link)
        self.assertIn("connected", self.api.telegram_texts("777")[0])

    def test_a_wrong_or_bare_code_does_not_connect_anyone(self) -> None:
        self.owner.telegram_link_code = "abc123"

        for text in ("/start nope", "abc123", "/start"):
            with self.subTest(text=text):
                self.api.updates = []
                self.api.add_update("x_user", 777, text=text)

                self._link()

                self.assertFalse(self.owner.telegram_chat_id)

    def test_a_code_sent_from_a_group_does_not_connect_the_chat(self) -> None:
        self.owner.telegram_link_code = "abc123"
        self.api.add_update("x_user", -100, chat_type="group", text="/start abc123")

        self._link()

        self.assertFalse(self.owner.telegram_chat_id)

    def test_a_group_chat_is_never_linked_by_username(self) -> None:
        self.owner.telegram_username = "group_user"
        self.api.add_update("group_user", -100, chat_type="supergroup")

        linked = self._link()

        self.assertEqual(linked, 0)
        self.assertFalse(self.owner.telegram_chat_id)

    def test_linking_without_candidates_does_not_call_telegram(self) -> None:
        linked = NotificationService(self.env).link_telegram_chats(self.env["res.partner"])

        self.assertEqual(linked, 0)
        self.assertFalse(self.api.calls)
