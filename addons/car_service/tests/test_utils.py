from odoo.tests import BaseCase, tagged

from ..utils import normalize_phone, normalize_telegram_username


@tagged("post_install", "-at_install")
class TestNormalizePhone(BaseCase):
    def test_every_format_gives_the_same_number(self) -> None:
        for raw in ("+380 (67) 123-45-67", "380671234567", "0671234567", " 38 067 123 45 67 "):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone(raw), "380671234567")

    def test_input_without_digits_gives_an_empty_string(self) -> None:
        for raw in (None, "", "n/a"):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone(raw), "")


@tagged("post_install", "-at_install")
class TestNormalizeTelegramUsername(BaseCase):
    def test_spaces_and_the_at_sign_are_dropped(self) -> None:
        self.assertEqual(normalize_telegram_username("  @Some_User "), "Some_User")

    def test_only_spaces_and_at_signs_give_an_empty_string(self) -> None:
        self.assertEqual(normalize_telegram_username(" @ "), "")
