import os

import requests
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DAYS_DUE, CarServiceCase


@tagged("post_install", "-at_install")
class TestTelegramChannel(CarServiceCase):
    def test_message_goes_to_the_linked_chat(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_chat_id="555")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        texts = self.api.telegram_texts("555")

        self.assertEqual(len(texts), 1)
        self.assertIn("KA2222AA", texts[0])
        self.assertIn("Telegram", self._messages(order.maintenance_lead_id))

    def test_chat_is_found_by_username(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_username="@Some_User")
        self.api.add_update("some_user", 777)
        self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        texts = self.api.telegram_texts("777")

        self.assertEqual(self.owner.telegram_chat_id, "777")
        self.assertTrue(any("is due for maintenance" in text for text in texts))

    def test_customer_who_did_not_press_start_is_reported(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_username="ghost_user")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertIn("Start", self._messages(order.maintenance_lead_id))
        self.assertTrue(order.reminder_sent)

    def test_missing_token_means_no_request(self) -> None:
        self._enable_telegram("")
        self._owner_uses("telegram", telegram_chat_id="555")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(self.api.calls)
        self.assertIn("not configured", self._messages(order.maintenance_lead_id).lower())

    def test_refusal_from_telegram_is_reported(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_chat_id="555")
        self.api.refuse = True
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertIn("refused", self._messages(order.maintenance_lead_id))
        self.assertTrue(order.reminder_sent)

    def test_token_comes_from_the_environment(self) -> None:
        os.environ["TELEGRAM_BOT_TOKEN"] = "ENVTOKEN"
        self._owner_uses("telegram", telegram_chat_id="555")
        self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(all("botENVTOKEN/" in call.url for call in self.api.calls))
        self.assertTrue(self.api.telegram_messages)

    def test_system_parameter_overrides_the_environment_token(self) -> None:
        os.environ["TELEGRAM_BOT_TOKEN"] = "ENVTOKEN"
        self._enable_telegram("PARAMTOKEN")
        self._owner_uses("telegram", telegram_chat_id="555")
        self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(all("botPARAMTOKEN/" in call.url for call in self.api.calls))
        self.assertTrue(self.api.telegram_messages)

    @mute_logger("odoo.addons.car_service.services.notifications")
    def test_network_error_never_shows_the_bot_token(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_chat_id="555")
        self.api.error = requests.ConnectionError("HTTPSConnectionPool: /botTESTTOKEN/sendMessage failed")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        text = self._messages(order.maintenance_lead_id)

        self.assertIn("unreachable", text)
        self.assertNotIn("TESTTOKEN", text)
