from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import CarServiceCase


@tagged("post_install", "-at_install")
class TestPartnerTelegram(CarServiceCase):
    def test_username_is_normalized(self) -> None:
        self.owner.telegram_username = "  @Some_User "

        self.assertEqual(self.owner.telegram_username, "Some_User")

    def test_username_with_spaces_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            self.owner.telegram_username = "no spaces allowed"

    def test_clearing_the_username_forgets_the_chat(self) -> None:
        self.owner.write({"telegram_username": "some_user", "telegram_chat_id": "555"})

        self.owner.telegram_username = False

        self.assertFalse(self.owner.telegram_chat_id)

    def test_write_resets_the_chat_only_where_the_username_changed(self) -> None:
        alpha = self.env["res.partner"].create(
            {"name": "Alpha", "telegram_username": "alpha_user", "telegram_chat_id": "1"}
        )
        beta = self.env["res.partner"].create(
            {"name": "Beta", "telegram_username": "beta_user", "telegram_chat_id": "2"}
        )

        (alpha | beta).write({"telegram_username": "alpha_user"})

        self.assertEqual(alpha.telegram_chat_id, "1")
        self.assertFalse(beta.telegram_chat_id)

    def test_mechanic_can_read_the_reminder_settings_of_a_customer(self) -> None:
        self._owner_uses("email")
        groups = self.env.ref("base.group_user") | self.env.ref("car_service.group_car_service_mechanic")
        mechanic = self.env["res.users"].create(
            {"name": "Access Mechanic", "login": "access_mechanic", "groups_id": [(6, 0, groups.ids)]}
        )

        partner = self.owner.with_user(mechanic)

        self.assertEqual(partner.reminder_channel_ids.mapped("code"), ["email"])
