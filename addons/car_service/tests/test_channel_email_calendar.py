from datetime import timedelta

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DAYS_DUE, DAYS_DUE_SOON, CarServiceCase


@tagged("post_install", "-at_install")
class TestEmailChannel(CarServiceCase):
    def test_no_channels_means_no_notification(self) -> None:
        order = self._delivered(DAYS_DUE)
        before = self.env["mail.mail"].search_count([])

        self.Order._cron_create_maintenance_leads()

        self.assertEqual(self.env["mail.mail"].search_count([]), before)
        self.assertTrue(order.maintenance_lead_id)

    def test_email_is_sent_to_the_customer(self) -> None:
        self._owner_uses("email")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        mail = self._mails_to("owner@example.com")

        self.assertEqual(len(mail), 1)
        self.assertIn("KA2222AA", mail.body_html)
        self.assertIn("Email", self._messages(order.maintenance_lead_id))

    def test_customer_without_an_address_is_reported(self) -> None:
        partner, vehicle = self._other_customer("No Mail", "KA 3333 AA")
        partner.reminder_channel_ids = self._channel("email")
        order = self._delivered(DAYS_DUE, vehicle)

        self.Order._cron_create_maintenance_leads()

        self.assertIn("no email", self._messages(order.maintenance_lead_id).lower())

    def test_html_in_the_customer_name_is_escaped(self) -> None:
        partner, vehicle = self._other_customer("<b>Evil</b>", "KA 6666 AA", email="evil@example.com")
        partner.reminder_channel_ids = self._channel("email")
        self._delivered(DAYS_DUE, vehicle)

        self.Order._cron_create_maintenance_leads()

        mail = self._mails_to("evil@example.com")

        self.assertTrue(mail)
        self.assertNotIn("<b>Evil</b>", mail.body_html)

    @mute_logger("odoo.addons.car_service.services.notifications")
    def test_a_failing_channel_does_not_block_the_others_or_leak_details(self) -> None:
        self._enable_telegram()
        self._owner_uses("telegram", "email", telegram_chat_id="555")
        self.api.error = RuntimeError("secret detail")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        text = self._messages(order.maintenance_lead_id)

        self.assertTrue(order.reminder_sent)
        self.assertTrue(self._mails_to("owner@example.com"))
        self.assertIn("Unexpected error", text)
        self.assertNotIn("secret detail", text)


@tagged("post_install", "-at_install")
class TestCalendarChannel(CarServiceCase):
    def test_customer_is_invited_to_an_all_day_event(self) -> None:
        self._owner_uses("calendar")
        order = self._delivered(DAYS_DUE_SOON)

        self.Order._cron_create_maintenance_leads()

        event = self._events_of(self.owner)

        self.assertEqual(len(event), 1)
        self.assertTrue(event.allday)
        self.assertEqual(event.start_date, order.maintenance_due_date)
        self.assertIn("KA2222AA", event.name)
        self.assertTrue(event.alarm_ids)

    def test_event_for_a_passed_date_moves_to_tomorrow(self) -> None:
        self._owner_uses("calendar")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertLess(order.maintenance_due_date, self.today)
        self.assertEqual(self._events_of(self.owner).start_date, self.today + timedelta(days=1))

    def test_customer_without_an_address_gets_no_event(self) -> None:
        partner, vehicle = self._other_customer("No Mail Calendar", "KA 4444 AA")
        partner.reminder_channel_ids = self._channel("calendar")
        order = self._delivered(DAYS_DUE, vehicle)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(self._events_of(partner))
        self.assertIn("no email", self._messages(order.maintenance_lead_id).lower())
