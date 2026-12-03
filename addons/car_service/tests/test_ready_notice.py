from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CarServiceCase

NOTIFY = "odoo.addons.car_service.services.notifications.NotificationService.notify"


@tagged("post_install", "-at_install")
class TestReadyNotice(CarServiceCase):
    def test_notice_is_emailed_once(self) -> None:
        self._owner_uses("email")
        order = self._done_order()

        self.Order._cron_notify_ready()
        self.Order._cron_notify_ready()

        mails = self._mails_to("owner@example.com")

        self.assertEqual(len(mails), 1)
        self.assertIn("ready", mails.subject.lower())
        self.assertIn("KA2222AA", mails.body_html)
        self.assertTrue(order.ready_notified)
        self.assertIn("Vehicle ready notification delivery", self._messages(order))

    def test_notice_has_no_calendar_event(self) -> None:
        self._owner_uses("email", "calendar")
        self._done_order()

        self.Order._cron_notify_ready()

        self.assertFalse(self._events_of(self.owner))

    def test_notice_is_skipped_for_delivered_orders(self) -> None:
        self._owner_uses("email")
        order = self._done_order()

        order.action_deliver()
        self.Order._cron_notify_ready()

        self.assertFalse(order.ready_notified)
        self.assertFalse(self._mails_to("owner@example.com"))

    def test_marking_an_order_done_schedules_the_ready_cron(self) -> None:
        cron = self.env.ref("car_service.ir_cron_notify_ready")
        triggers = self.env["ir.cron.trigger"]
        before = triggers.search_count([("cron_id", "=", cron.id)])

        self._done_order()

        self.assertEqual(triggers.search_count([("cron_id", "=", cron.id)]), before + 1)

    def test_notice_without_channels_sends_nothing(self) -> None:
        order = self._done_order()

        self.Order._cron_notify_ready()

        self.assertTrue(order.ready_notified)
        self.assertFalse(self._mails_to("owner@example.com"))

    def test_notice_text_goes_to_telegram(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_chat_id="555")
        self._done_order()

        self.Order._cron_notify_ready()

        (text,) = self.api.telegram_texts("555")

        self.assertIn("is ready", text)
        self.assertIn("KA2222AA", text)

    def test_notice_uses_its_own_whatsapp_template(self) -> None:
        self._enable_whatsapp(whatsapp_template="maintenance_tpl", whatsapp_ready_template="ready_tpl")
        self._owner_uses("whatsapp")
        self._done_order()

        self.Order._cron_notify_ready()

        (payload,) = self.api.whatsapp_messages

        self.assertEqual(payload["template"]["name"], "ready_tpl")
        self.assertEqual(len(payload["template"]["components"][0]["parameters"]), 1)

    def test_customer_with_only_a_link_code_is_reached_after_connecting(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", telegram_link_code="abc123")
        self.api.add_update("x_user", 888, text="/start abc123")
        self._done_order()

        self.Order._cron_notify_ready()

        texts = self.api.telegram_texts("888")

        self.assertEqual(self.owner.telegram_chat_id, "888")
        self.assertTrue(any("is ready" in text for text in texts))

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failed_notice_is_not_repeated(self) -> None:
        self._owner_uses("email")
        order = self._done_order()

        with patch(NOTIFY, side_effect=RuntimeError("boom")):
            self.Order._cron_notify_ready()
        self.Order._cron_notify_ready()

        self.assertTrue(order.ready_notified)
        self.assertFalse(self._mails_to("owner@example.com"))
