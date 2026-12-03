from datetime import timedelta
from typing import Any
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DAYS_DUE, DAYS_DUE_SOON, DAYS_EXPIRED, DAYS_NOT_DUE, CarServiceCase

NOTIFY = "odoo.addons.car_service.services.notifications.NotificationService.notify"


@tagged("post_install", "-at_install")
class TestMaintenanceDueDate(CarServiceCase):
    def test_due_date_is_six_months_after_delivery(self) -> None:
        order = self._delivered(0)

        order.date_delivered = fields.Date.to_date("2026-01-31")

        self.assertEqual(order.maintenance_due_date, fields.Date.to_date("2026-07-31"))

    def test_due_date_follows_the_interval_parameter(self) -> None:
        self.params.set_param("car_service.maintenance_interval_months", "3")
        order = self._delivered(0)

        order.date_delivered = fields.Date.to_date("2026-01-15")

        self.assertEqual(order.maintenance_due_date, fields.Date.to_date("2026-04-15"))

    def test_undelivered_order_has_no_due_date(self) -> None:
        order = self.Order.create({"vehicle_id": self.vehicle.id})

        self.assertFalse(order.maintenance_due_date)


@tagged("post_install", "-at_install")
class TestMaintenanceCron(CarServiceCase):
    def test_cron_creates_a_lead_for_a_due_order(self) -> None:
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        lead = order.maintenance_lead_id

        self.assertTrue(lead)
        self.assertTrue(order.reminder_sent)
        self.assertEqual(lead.partner_id, self.owner)
        self.assertIn("KA2222AA", lead.name)
        self.assertEqual(lead.phone, self.owner.mobile)

    def test_cron_does_not_duplicate_leads(self) -> None:
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()
        self.Order._cron_create_maintenance_leads()

        leads = self.env["crm.lead"].search([("partner_id", "=", self.owner.id)])

        self.assertEqual(leads, order.maintenance_lead_id)

    def test_cron_skips_orders_not_yet_due(self) -> None:
        order = self._delivered(DAYS_NOT_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)
        self.assertFalse(order.maintenance_lead_id)

    def test_cron_starts_before_the_due_date(self) -> None:
        self.params.set_param("car_service.reminder_days_before", "14")
        order = self._delivered(DAYS_DUE_SOON)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(order.reminder_sent)

    def test_cron_ignores_orders_that_are_not_delivered(self) -> None:
        order = self.Order.create({"vehicle_id": self.vehicle.id})
        order.date_delivered = self.today - timedelta(days=DAYS_EXPIRED)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)

    def test_cron_skips_orders_overdue_for_longer_than_the_grace_period(self) -> None:
        order = self._delivered(DAYS_EXPIRED)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.reminder_sent)
        self.assertFalse(order.maintenance_lead_id)

    def test_older_order_is_superseded_by_a_newer_one(self) -> None:
        older = self._delivered(DAYS_DUE + 30)
        newer = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertTrue(older.reminder_sent)
        self.assertFalse(older.maintenance_lead_id)
        self.assertTrue(newer.maintenance_lead_id)

    def test_reminder_flag_is_not_copied(self) -> None:
        order = self._delivered(DAYS_DUE)
        self.Order._cron_create_maintenance_leads()

        self.assertFalse(order.copy().reminder_sent)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failed_notification_keeps_the_flag(self) -> None:
        order = self._delivered(DAYS_DUE)

        with patch(NOTIFY, side_effect=RuntimeError("boom")):
            self.Order._cron_create_maintenance_leads()

        self.assertTrue(order.reminder_sent)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failed_notification_is_never_repeated(self) -> None:
        self._delivered(DAYS_DUE)

        with patch(NOTIFY, side_effect=RuntimeError("boom")):
            self.Order._cron_create_maintenance_leads()
        self.Order._cron_create_maintenance_leads()

        self.assertEqual(self.env["crm.lead"].search_count([("partner_id", "=", self.owner.id)]), 1)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_one_failing_order_does_not_block_the_others(self) -> None:
        _, other_vehicle = self._other_customer("Other Owner", "KA 5555 AA")
        first = self._delivered(DAYS_DUE + 10)
        second = self._delivered(DAYS_DUE, other_vehicle)
        original = type(first)._create_maintenance_lead

        def fail_for_first(order: Any) -> Any:
            if order.id == first.id:
                raise RuntimeError("cannot create")

            return original(order)

        with patch.object(type(first), "_create_maintenance_lead", autospec=True, side_effect=fail_for_first):
            self.Order._cron_create_maintenance_leads()

        self.assertFalse(first.reminder_sent)
        self.assertTrue(second.reminder_sent)
