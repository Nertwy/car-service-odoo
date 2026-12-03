import os
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import requests
from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from ..services import NotificationService
from ..utils import normalize_phone

POST = "odoo.addons.car_service.services.http.requests.post"


class FakeResponse:
    def __init__(self, payload: dict, ok: bool = True) -> None:
        self.payload = payload
        self.ok = ok
        self.status_code = 200 if ok else 400
        self.text = str(payload)

    def json(self) -> dict:
        return self.payload


def telegram_updates(
    username: str, chat_id: int, chat_type: str = "private", text: str = ""
) -> FakeResponse:
    chat = {"id": chat_id, "type": chat_type}
    message = {"from": {"username": username}, "chat": chat, "text": text}
    return FakeResponse({"ok": True, "result": [{"message": message}]})


@tagged("post_install", "-at_install")
class TestPhone(TransactionCase):
    def test_normalize_phone_unifies_formats(self) -> None:
        for raw in ("+380 (67) 123-45-67", "380671234567", "0671234567", " 38 067 123 45 67 "):
            self.assertEqual(normalize_phone(raw), "380671234567", raw)

    def test_normalize_phone_handles_empty(self) -> None:
        self.assertEqual(normalize_phone(None), "")
        self.assertEqual(normalize_phone("n/a"), "")


@tagged("post_install", "-at_install")
class TestOrderChatterAndOverdue(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.owner = cls.env["res.partner"].create({"name": "Chatter Owner"})
        cls.vehicle = cls.env["car.vehicle"].create(
            {"license_plate": "KA 1111 AA", "owner_id": cls.owner.id}
        )
        cls.mechanic = cls.env["res.users"].create(
            {"name": "Chatter Mechanic", "login": "chatter_mech"}
        )
        cls.env.company.partner_id.lang = "en_US"
        cls.today = fields.Date.context_today(cls.env["car.service.order"])

    def _order(self, **vals: Any) -> Any:
        return self.env["car.service.order"].create({"vehicle_id": self.vehicle.id, **vals})

    def _messages(self, record: Any) -> str:
        return " ".join(record.message_ids.mapped("body") or [])

    def _flush_tracking(self) -> None:
        self.env.flush_all()
        self.env.cr.flush()

    def test_stage_change_is_logged_in_chatter(self) -> None:
        order = self._order(mechanic_id=self.mechanic.id)
        self._flush_tracking()
        order.action_start_diagnostics()
        self._flush_tracking()
        tracked = order.message_ids.tracking_value_ids.filtered(
            lambda v: v.field_id.name == "state"
        )

        self.assertEqual(len(tracked), 1)

    def test_mechanic_change_is_logged_in_chatter(self) -> None:
        order = self._order()
        self._flush_tracking()
        order.mechanic_id = self.mechanic
        self._flush_tracking()
        tracked = order.message_ids.tracking_value_ids.filtered(
            lambda v: v.field_id.name == "mechanic_id"
        )

        self.assertEqual(len(tracked), 1)

    def test_order_past_deadline_is_overdue(self) -> None:
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
        )

        self.assertTrue(order.is_overdue)

    def test_order_with_future_or_no_deadline_is_not_overdue(self) -> None:
        self.assertFalse(self._order(date_deadline=self.today + timedelta(days=1)).is_overdue)
        self.assertFalse(self._order().is_overdue)

    def test_finished_orders_are_not_overdue(self) -> None:
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
            mechanic_id=self.mechanic.id,
            line_ids=[(0, 0, {"name": "Oil", "price_unit": 10.0})],
        )

        order.action_start_diagnostics()
        order.action_start_repair()
        order.action_mark_done()

        self.assertFalse(order.is_overdue)

    def test_cron_flags_orders_whose_deadline_passed_overnight(self) -> None:
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
            mechanic_id=self.mechanic.id,
        )
        order.is_overdue = False

        self.env["car.service.order"]._cron_update_overdue()

        self.assertTrue(order.is_overdue)
        self.assertIn("overdue", self._messages(order).lower())

        activity = order.activity_ids

        self.assertEqual(activity.user_id, self.mechanic)

    def test_cron_notifies_about_overdue_only_once(self) -> None:
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
            mechanic_id=self.mechanic.id,
        )
        order.is_overdue = False
        orders = self.env["car.service.order"]

        orders._cron_update_overdue()
        orders._cron_update_overdue()

        self.assertEqual(len(order.activity_ids), 1)
        self.assertEqual(self._messages(order).lower().count("overdue"), 1)

    def test_overdue_order_without_mechanic_gets_no_activity(self) -> None:
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
        )
        order.is_overdue = False

        self.env["car.service.order"]._cron_update_overdue()

        self.assertTrue(order.is_overdue)
        self.assertFalse(order.activity_ids)


@tagged("post_install", "-at_install")
class TestMaintenanceReminders(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.owner = cls.env["res.partner"].create(
            {
                "name": "Reminder Owner",
                "email": "owner@example.com",
                "mobile": "+380 (50) 111-22-33",
            }
        )
        cls.vehicle = cls.env["car.vehicle"].create(
            {"license_plate": "KA 2222 AA", "owner_id": cls.owner.id}
        )
        cls.mechanic = cls.env["res.users"].create(
            {"name": "Reminder Mechanic", "login": "reminder_mech"}
        )
        cls.env.company.partner_id.lang = "en_US"
        cls.today = fields.Date.context_today(cls.env["car.service.order"])
        cls.Order = cls.env["car.service.order"]

    def setUp(self) -> None:
        super().setUp()
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)

    def _channel(self, code: str) -> Any:
        return self.env.ref(f"car_service.reminder_channel_{code}")

    def _delivered(self, delivered_days_ago: int, vehicle: Any = None) -> Any:
        order = self.Order.create(
            {
                "vehicle_id": (vehicle or self.vehicle).id,
                "mechanic_id": self.mechanic.id,
                "line_ids": [(0, 0, {"name": "Oil change", "price_unit": 300.0})],
            }
        )

        order.action_start_diagnostics()
        order.action_start_repair()
        order.action_mark_done()
        order.action_deliver()
        order.date_delivered = self.today - timedelta(days=delivered_days_ago)

        return order

    def _lead_text(self, lead: Any) -> str:
        return " ".join(lead.message_ids.mapped("body"))

    def test_due_date_is_six_months_after_delivery(self) -> None:
        order = self._delivered(0)
        order.date_delivered = fields.Date.to_date("2026-01-31")

        self.assertEqual(order.maintenance_due_date, fields.Date.to_date("2026-07-31"))

    def test_due_date_follows_interval_parameter(self) -> None:
        self.params.set_param("car_service.maintenance_interval_months", "3")
        order = self._delivered(0)
        order.date_delivered = fields.Date.to_date("2026-01-15")

        self.assertEqual(order.maintenance_due_date, fields.Date.to_date("2026-04-15"))

    def test_undelivered_order_has_no_due_date(self) -> None:
        order = self.Order.create({"vehicle_id": self.vehicle.id})

        self.assertFalse(order.maintenance_due_date)

    def test_cron_creates_lead_for_due_order(self) -> None:
        order = self._delivered(200)

        self.Order._cron_create_maintenance_leads()

        lead = order.maintenance_lead_id

        self.assertTrue(lead)
        self.assertTrue(order.reminder_sent)
        self.assertEqual(lead.partner_id, self.owner)
        self.assertIn("KA2222AA", lead.name)
        self.assertEqual(lead.phone, self.owner.mobile)

    def test_cron_does_not_duplicate_leads(self) -> None:
        order = self._delivered(200)

        self.Order._cron_create_maintenance_leads()
        self.Order._cron_create_maintenance_leads()

        leads = self.env["crm.lead"].search([("partner_id", "=", self.owner.id)])

        self.assertEqual(len(leads), 1)
        self.assertEqual(order.maintenance_lead_id, leads)

    def test_cron_skips_orders_not_yet_due(self) -> None:
        order = self._delivered(30)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)
        self.assertFalse(order.maintenance_lead_id)

    def test_cron_starts_before_due_date(self) -> None:
        self.params.set_param("car_service.reminder_days_before", "14")
        order = self._delivered(182 - 10)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(order.reminder_sent)

    def test_cron_ignores_orders_that_are_not_delivered(self) -> None:
        order = self.Order.create({"vehicle_id": self.vehicle.id})
        order.date_delivered = self.today - timedelta(days=400)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)

    def test_older_order_is_superseded_by_a_newer_one(self) -> None:
        older = self._delivered(230)
        newer = self._delivered(200)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(older.reminder_sent)
        self.assertFalse(older.maintenance_lead_id)
        self.assertTrue(newer.maintenance_lead_id)

    def test_reminder_flag_is_not_copied(self) -> None:
        order = self._delivered(200)
        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.copy().reminder_sent)

    def test_no_channels_means_no_notification(self) -> None:
        order = self._delivered(200)
        before = self.env["mail.mail"].search_count([])

        self.Order._cron_create_maintenance_leads()

        self.assertEqual(self.env["mail.mail"].search_count([]), before)
        self.assertTrue(order.maintenance_lead_id)

    def test_email_channel_sends_mail_to_customer(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email")
        order = self._delivered(200)

        self.Order._cron_create_maintenance_leads()

        mail = self.env["mail.mail"].search([("email_to", "=", "owner@example.com")])

        self.assertEqual(len(mail), 1)
        self.assertIn("KA2222AA", mail.body_html)
        self.assertIn("Email", self._lead_text(order.maintenance_lead_id))

    def test_email_channel_without_address_is_reported(self) -> None:
        partner = self.env["res.partner"].create({"name": "No Mail"})
        partner.reminder_channel_ids = self._channel("email")
        vehicle = self.env["car.vehicle"].create(
            {"license_plate": "KA 3333 AA", "owner_id": partner.id}
        )
        order = self._delivered(200, vehicle)

        self.Order._cron_create_maintenance_leads()

        self.assertIn("no email", self._lead_text(order.maintenance_lead_id).lower())

    def test_calendar_channel_invites_customer_to_event(self) -> None:
        self.owner.reminder_channel_ids = self._channel("calendar")
        order = self._delivered(172)

        self.Order._cron_create_maintenance_leads()

        event = self.env["calendar.event"].search([("partner_ids", "in", self.owner.id)])

        self.assertEqual(len(event), 1)
        self.assertTrue(event.allday)
        self.assertEqual(event.start_date, order.maintenance_due_date)
        self.assertIn("KA2222AA", event.name)
        self.assertTrue(event.alarm_ids)

    def test_calendar_event_for_a_passed_date_moves_to_tomorrow(self) -> None:
        self.owner.reminder_channel_ids = self._channel("calendar")
        order = self._delivered(200)

        self.Order._cron_create_maintenance_leads()

        event = self.env["calendar.event"].search([("partner_ids", "in", self.owner.id)])

        self.assertLess(order.maintenance_due_date, self.today)
        self.assertEqual(event.start_date, self.today + timedelta(days=1))

    def test_calendar_channel_needs_an_email_address(self) -> None:
        partner = self.env["res.partner"].create({"name": "No Mail Calendar"})
        partner.reminder_channel_ids = self._channel("calendar")
        vehicle = self.env["car.vehicle"].create(
            {"license_plate": "KA 4444 AA", "owner_id": partner.id}
        )
        order = self._delivered(200, vehicle)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(self.env["calendar.event"].search([("partner_ids", "in", partner.id)]))
        self.assertIn("no email", self._lead_text(order.maintenance_lead_id).lower())

    def test_telegram_channel_sends_message_to_linked_chat(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        order = self._delivered(200)

        with patch(POST, return_value=FakeResponse({"ok": True})) as post:
            self.Order._cron_create_maintenance_leads()

        post.assert_called_once()

        url = post.call_args.args[0]

        self.assertIn("botTESTTOKEN/sendMessage", url)
        self.assertEqual(post.call_args.kwargs["json"]["chat_id"], "555")
        self.assertIn("KA2222AA", post.call_args.kwargs["json"]["text"])
        self.assertIn("Telegram", self._lead_text(order.maintenance_lead_id))

    def test_telegram_chat_is_found_by_username(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_username": "@Some_User"}
        )
        self._delivered(200)
        responses = [
            telegram_updates("some_user", 777),
            FakeResponse({"ok": True}),
            FakeResponse({"ok": True}),
        ]

        with patch(POST, side_effect=responses) as post:
            self.Order._cron_create_maintenance_leads()

        self.assertEqual(self.owner.telegram_chat_id, "777")
        self.assertEqual(post.call_count, 3)
        self.assertIn("is due for maintenance", post.call_args.kwargs["json"]["text"])
        self.assertEqual(post.call_args.kwargs["json"]["chat_id"], "777")

    def test_telegram_without_start_in_bot_is_reported(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_username": "ghost_user"}
        )
        order = self._delivered(200)

        with patch(POST, return_value=FakeResponse({"ok": True, "result": []})):
            self.Order._cron_create_maintenance_leads()

        self.assertIn("Start", self._lead_text(order.maintenance_lead_id))
        self.assertTrue(order.reminder_sent)

    def test_telegram_without_token_does_not_call_the_api(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        order = self._delivered(200)

        with patch(POST) as post:
            self.Order._cron_create_maintenance_leads()

        post.assert_not_called()
        self.assertIn("not configured", self._lead_text(order.maintenance_lead_id).lower())

    def test_whatsapp_without_config_gives_manual_link(self) -> None:
        self.params.set_param("car_service.whatsapp_token", "")
        self.owner.reminder_channel_ids = self._channel("whatsapp")
        order = self._delivered(200)

        with patch(POST) as post:
            self.Order._cron_create_maintenance_leads()

        post.assert_not_called()

        text = self._lead_text(order.maintenance_lead_id)

        self.assertIn("https://wa.me/380501112233", text)

    def test_whatsapp_sends_through_cloud_api(self) -> None:
        self.params.set_param("car_service.whatsapp_token", "WATOKEN")
        self.params.set_param("car_service.whatsapp_phone_number_id", "1234567890")
        self.owner.reminder_channel_ids = self._channel("whatsapp")
        self._delivered(200)
        with patch(POST, return_value=FakeResponse({"messages": [{"id": "wamid"}]})) as post:
            self.Order._cron_create_maintenance_leads()

        post.assert_called_once()
        self.assertIn("/1234567890/messages", post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs["json"]["to"], "380501112233")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer WATOKEN")

    def test_whatsapp_uses_template_when_configured(self) -> None:
        self.params.set_param("car_service.whatsapp_token", "WATOKEN")
        self.params.set_param("car_service.whatsapp_phone_number_id", "1234567890")
        self.params.set_param("car_service.whatsapp_template", "service_reminder")
        self.owner.reminder_channel_ids = self._channel("whatsapp")
        self._delivered(200)
        with patch(POST, return_value=FakeResponse({"messages": [{"id": "wamid"}]})) as post:
            self.Order._cron_create_maintenance_leads()

        payload = post.call_args.kwargs["json"]

        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["template"]["name"], "service_reminder")

    @mute_logger("odoo.addons.car_service.services.notifications")
    def test_unexpected_error_does_not_block_others_or_leak_details(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {
                "reminder_channel_ids": self._channel("telegram") | self._channel("email"),
                "telegram_chat_id": "555",
            }
        )
        order = self._delivered(200)

        with patch(POST, side_effect=RuntimeError("secret detail")):
            self.Order._cron_create_maintenance_leads()

        text = self._lead_text(order.maintenance_lead_id)

        self.assertTrue(order.reminder_sent)
        self.assertTrue(self.env["mail.mail"].search([("email_to", "=", "owner@example.com")]))
        self.assertIn("Unexpected error", text)
        self.assertNotIn("secret detail", text)

    @mute_logger("odoo.addons.car_service.services.notifications")
    def test_network_error_never_shows_the_bot_token(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        order = self._delivered(200)
        error = requests.ConnectionError("HTTPSConnectionPool: /botTESTTOKEN/sendMessage failed")

        with patch(POST, side_effect=error):
            self.Order._cron_create_maintenance_leads()

        text = self._lead_text(order.maintenance_lead_id)

        self.assertIn("unreachable", text)
        self.assertNotIn("TESTTOKEN", text)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failed_notification_keeps_the_flag_and_never_repeats(self) -> None:
        order = self._delivered(200)
        notify = "odoo.addons.car_service.services.notifications.NotificationService.notify"

        with patch(notify, side_effect=RuntimeError("boom")):
            self.Order._cron_create_maintenance_leads()
        self.Order._cron_create_maintenance_leads()

        self.assertTrue(order.reminder_sent)

        leads = self.env["crm.lead"].search([("partner_id", "=", self.owner.id)])

        self.assertEqual(len(leads), 1)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_one_failing_order_does_not_block_the_others(self) -> None:
        other_owner = self.env["res.partner"].create({"name": "Other Owner"})
        other_vehicle = self.env["car.vehicle"].create(
            {"license_plate": "KA 5555 AA", "owner_id": other_owner.id}
        )
        first = self._delivered(210)
        second = self._delivered(200, other_vehicle)
        original = type(first)._create_maintenance_lead

        def fail_for_first(order: Any) -> Any:
            if order.id == first.id:
                raise RuntimeError("cannot create")
            return original(order)

        with patch.object(
            type(first), "_create_maintenance_lead", autospec=True, side_effect=fail_for_first
        ):
            self.Order._cron_create_maintenance_leads()

        self.assertFalse(first.reminder_sent)
        self.assertTrue(second.reminder_sent)

    def test_cron_skips_orders_overdue_for_longer_than_the_grace_period(self) -> None:
        order = self._delivered(400)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)
        self.assertFalse(order.maintenance_lead_id)

    def test_telegram_token_comes_from_the_environment(self) -> None:
        os.environ["TELEGRAM_BOT_TOKEN"] = "ENVTOKEN"
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        self._delivered(200)
        with patch(POST, return_value=FakeResponse({"ok": True})) as post:
            self.Order._cron_create_maintenance_leads()

        self.assertIn("botENVTOKEN/sendMessage", post.call_args.args[0])

    def test_system_parameter_overrides_the_environment_token(self) -> None:
        os.environ["TELEGRAM_BOT_TOKEN"] = "ENVTOKEN"
        self.params.set_param("car_service.telegram_bot_token", "PARAMTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        self._delivered(200)
        with patch(POST, return_value=FakeResponse({"ok": True})) as post:
            self.Order._cron_create_maintenance_leads()

        self.assertIn("botPARAMTOKEN/sendMessage", post.call_args.args[0])

    def test_telegram_group_chat_is_never_linked(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.telegram_username = "group_user"

        with patch(POST, return_value=telegram_updates("group_user", -100, chat_type="supergroup")):
            linked = NotificationService(self.env).link_telegram_chats(self.owner)

        self.assertEqual(linked, 0)
        self.assertFalse(self.owner.telegram_chat_id)

    def test_reminder_html_is_escaped(self) -> None:
        partner = self.env["res.partner"].create(
            {"name": "<b>Evil</b>", "email": "evil@example.com"}
        )
        partner.reminder_channel_ids = self._channel("email")
        vehicle = self.env["car.vehicle"].create(
            {"license_plate": "KA 6666 AA", "owner_id": partner.id}
        )
        self._delivered(200, vehicle)
        self.Order._cron_create_maintenance_leads()

        mail = self.env["mail.mail"].search([("email_to", "=", "evil@example.com")])

        self.assertTrue(mail)
        self.assertNotIn("<b>Evil</b>", mail.body_html)

    def test_mechanic_can_read_reminder_settings_of_a_customer(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email")
        mechanic = self.env["res.users"].create(
            {
                "name": "Access Mechanic",
                "login": "access_mechanic",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("base.group_user").id,
                            self.env.ref("car_service.group_car_service_mechanic").id,
                        ],
                    )
                ],
            }
        )
        partner = self.owner.with_user(mechanic)

        self.assertEqual(partner.reminder_channel_ids.mapped("code"), ["email"])

    def test_telegram_username_is_normalized_and_validated(self) -> None:
        self.owner.telegram_username = "  @Some_User "

        self.assertEqual(self.owner.telegram_username, "Some_User")
        with self.assertRaises(ValidationError):
            self.owner.telegram_username = "no spaces allowed"

    def test_clearing_the_username_forgets_the_chat(self) -> None:
        self.owner.write({"telegram_username": "some_user", "telegram_chat_id": "555"})
        self.owner.telegram_username = False

        self.assertFalse(self.owner.telegram_chat_id)

    def test_write_resets_chat_only_where_the_username_changed(self) -> None:
        alpha = self.env["res.partner"].create(
            {"name": "Alpha", "telegram_username": "alpha_user", "telegram_chat_id": "1"}
        )
        beta = self.env["res.partner"].create(
            {"name": "Beta", "telegram_username": "beta_user", "telegram_chat_id": "2"}
        )
        (alpha | beta).write({"telegram_username": "alpha_user"})

        self.assertEqual(alpha.telegram_chat_id, "1")
        self.assertFalse(beta.telegram_chat_id)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_overdue_failure_of_one_order_does_not_block_the_others(self) -> None:
        today = fields.Date.context_today(self.Order)
        vals = {
            "vehicle_id": self.vehicle.id,
            "date_received": today - timedelta(days=10),
            "date_deadline": today - timedelta(days=1),
        }
        first, second = self.Order.create([vals, vals])
        (first | second).write({"is_overdue": False})
        original = type(first)._notify_overdue

        def fail_for_first(orders: Any) -> None:
            if first in orders:
                raise RuntimeError("cannot notify")
            return original(orders)

        with patch.object(
            type(first), "_notify_overdue", autospec=True, side_effect=fail_for_first
        ):
            self.Order._cron_update_overdue()

        self.assertFalse(first.is_overdue)
        self.assertTrue(second.is_overdue)

    def _done_order(self, vehicle: Any = None) -> Any:
        order = self.Order.create(
            {
                "vehicle_id": (vehicle or self.vehicle).id,
                "mechanic_id": self.mechanic.id,
                "line_ids": [(0, 0, {"name": "Oil change", "price_unit": 300.0})],
            }
        )

        order.action_start_diagnostics()
        order.action_start_repair()
        order.action_mark_done()

        return order

    def test_ready_notice_is_emailed_once(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email")
        order = self._done_order()

        self.Order._cron_notify_ready()
        self.Order._cron_notify_ready()

        mails = self.env["mail.mail"].search([("email_to", "=", "owner@example.com")])

        self.assertEqual(len(mails), 1)
        self.assertIn("ready", mails.subject.lower())
        self.assertIn("KA2222AA", mails.body_html)
        self.assertTrue(order.ready_notified)
        self.assertIn("Vehicle ready notification delivery", self._messages(order))

    def _messages(self, record: Any) -> str:
        return " ".join(record.message_ids.mapped("body"))

    def test_ready_notice_has_no_calendar_event(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email") | self._channel("calendar")
        self._done_order()
        self.Order._cron_notify_ready()

        self.assertFalse(self.env["calendar.event"].search([("partner_ids", "in", self.owner.id)]))

    def test_ready_notice_is_skipped_for_delivered_orders(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email")
        order = self._done_order()

        order.action_deliver()
        self.Order._cron_notify_ready()

        self.assertFalse(order.ready_notified)
        self.assertFalse(self.env["mail.mail"].search([("email_to", "=", "owner@example.com")]))

    def test_marking_an_order_done_schedules_the_ready_cron(self) -> None:
        cron = self.env.ref("car_service.ir_cron_notify_ready")
        triggers = self.env["ir.cron.trigger"]
        before = triggers.search_count([("cron_id", "=", cron.id)])
        self._done_order()

        self.assertEqual(triggers.search_count([("cron_id", "=", cron.id)]), before + 1)

    def test_ready_notice_without_channels_sends_nothing(self) -> None:
        order = self._done_order()

        self.Order._cron_notify_ready()

        self.assertTrue(order.ready_notified)
        self.assertFalse(self.env["mail.mail"].search([("email_to", "=", "owner@example.com")]))

    def test_ready_notice_text_goes_to_telegram(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_chat_id": "555"}
        )
        self._done_order()
        with patch(POST, return_value=FakeResponse({"ok": True})) as post:
            self.Order._cron_notify_ready()

        text = post.call_args.kwargs["json"]["text"]

        self.assertIn("is ready", text)
        self.assertIn("KA2222AA", text)

    def test_ready_notice_uses_its_own_whatsapp_template(self) -> None:
        self.params.set_param("car_service.whatsapp_token", "WATOKEN")
        self.params.set_param("car_service.whatsapp_phone_number_id", "1234567890")
        self.params.set_param("car_service.whatsapp_template", "maintenance_tpl")
        self.params.set_param("car_service.whatsapp_ready_template", "ready_tpl")
        self.owner.reminder_channel_ids = self._channel("whatsapp")
        self._done_order()
        with patch(POST, return_value=FakeResponse({"messages": [{"id": "wamid"}]})) as post:
            self.Order._cron_notify_ready()

        template = post.call_args.kwargs["json"]["template"]

        self.assertEqual(template["name"], "ready_tpl")
        self.assertEqual(len(template["components"][0]["parameters"]), 1)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failed_ready_notice_is_not_repeated(self) -> None:
        self.owner.reminder_channel_ids = self._channel("email")
        order = self._done_order()
        notify = "odoo.addons.car_service.services.notifications.NotificationService.notify"

        with patch(notify, side_effect=RuntimeError("boom")):
            self.Order._cron_notify_ready()
        self.Order._cron_notify_ready()

        self.assertTrue(order.ready_notified)
        self.assertFalse(self.env["mail.mail"].search([("email_to", "=", "owner@example.com")]))

    def test_telegram_link_is_created_from_the_bot_name(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        response = FakeResponse({"ok": True, "result": {"username": "my_service_bot"}})

        with patch(POST, return_value=response):
            self.owner.action_create_telegram_link()

        code = self.owner.telegram_link_code

        self.assertTrue(code)
        self.assertEqual(self.owner.telegram_link, f"https://t.me/my_service_bot?start={code}")

    def test_telegram_link_needs_a_bot_token(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "")

        with self.assertRaises(UserError):
            self.owner.action_create_telegram_link()

    def test_telegram_link_fails_clearly_when_the_bot_name_is_missing(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        with patch(POST, return_value=FakeResponse({"ok": False}, ok=False)):
            with self.assertRaises(UserError):
                self.owner.action_create_telegram_link()

        self.assertFalse(self.owner.telegram_link_code)

    def test_start_with_the_code_connects_the_chat_without_a_username(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"telegram_link_code": "abc123", "telegram_link": "https://t.me/b?start=abc123"}
        )
        updates = telegram_updates("anyone_at_all", 777, text="/start abc123")

        with patch(POST, side_effect=[updates, FakeResponse({"ok": True})]) as post:
            self.env["car.reminder.service"]._cron_link_telegram()

        self.assertEqual(self.owner.telegram_chat_id, "777")
        self.assertFalse(self.owner.telegram_link_code)
        self.assertFalse(self.owner.telegram_link)

        greeting = post.call_args.kwargs["json"]

        self.assertEqual(greeting["chat_id"], "777")
        self.assertIn("connected", greeting["text"])

    def test_a_wrong_or_bare_code_does_not_connect_anyone(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.telegram_link_code = "abc123"
        for text in ("/start nope", "abc123", "/start"):
            with patch(POST, return_value=telegram_updates("x_user", 777, text=text)):
                NotificationService(self.env).link_telegram_chats(self.owner)

            self.assertFalse(self.owner.telegram_chat_id, text)

    def test_a_code_sent_from_a_group_does_not_connect_the_chat(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.telegram_link_code = "abc123"
        updates = telegram_updates("x_user", -100, chat_type="group", text="/start abc123")

        with patch(POST, return_value=updates):
            NotificationService(self.env).link_telegram_chats(self.owner)

        self.assertFalse(self.owner.telegram_chat_id)

    def test_linking_without_candidates_does_not_call_telegram(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        with patch(POST) as post:
            linked = NotificationService(self.env).link_telegram_chats(self.env["res.partner"])

        self.assertEqual(linked, 0)
        post.assert_not_called()

    def test_a_customer_with_only_a_link_code_can_receive_after_connecting(self) -> None:
        self.params.set_param("car_service.telegram_bot_token", "TESTTOKEN")
        self.owner.write(
            {"reminder_channel_ids": self._channel("telegram"), "telegram_link_code": "abc123"}
        )
        self._done_order()
        responses = [
            telegram_updates("x_user", 888, text="/start abc123"),
            FakeResponse({"ok": True}),
            FakeResponse({"ok": True}),
        ]

        with patch(POST, side_effect=responses) as post:
            self.Order._cron_notify_ready()

        self.assertEqual(self.owner.telegram_chat_id, "888")
        self.assertEqual(post.call_count, 3)
        self.assertIn("is ready", post.call_args.kwargs["json"]["text"])
