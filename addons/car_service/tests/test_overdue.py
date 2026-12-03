from datetime import timedelta
from typing import Any
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CarServiceCase


@tagged("post_install", "-at_install")
class TestOrderChatter(CarServiceCase):
    def _order(self, **vals: Any) -> Any:
        return self.Order.create({"vehicle_id": self.vehicle.id, **vals})

    def _flush_tracking(self) -> None:
        self.env.flush_all()
        self.env.cr.flush()

    def _tracked(self, order: Any, field: str) -> Any:
        self._flush_tracking()

        return order.message_ids.tracking_value_ids.filtered(lambda v: v.field_id.name == field)

    def test_stage_change_is_logged_in_chatter(self) -> None:
        order = self._order(mechanic_id=self.mechanic.id)
        self._flush_tracking()

        order.action_start_diagnostics()

        self.assertEqual(len(self._tracked(order, "state")), 1)

    def test_mechanic_change_is_logged_in_chatter(self) -> None:
        order = self._order()
        self._flush_tracking()

        order.mechanic_id = self.mechanic

        self.assertEqual(len(self._tracked(order, "mechanic_id")), 1)


@tagged("post_install", "-at_install")
class TestOverdue(CarServiceCase):
    def _order(self, **vals: Any) -> Any:
        return self.Order.create({"vehicle_id": self.vehicle.id, **vals})

    def _late_order(self, **vals: Any) -> Any:
        """Create an open order whose deadline passed yesterday and which the cron has not flagged yet."""
        order = self._order(
            date_received=self.today - timedelta(days=10),
            date_deadline=self.today - timedelta(days=1),
            **vals,
        )
        order.is_overdue = False

        return order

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
        order = self._late_order(mechanic_id=self.mechanic.id)

        self.Order._cron_update_overdue()

        self.assertTrue(order.is_overdue)
        self.assertIn("overdue", self._messages(order).lower())
        self.assertEqual(order.activity_ids.user_id, self.mechanic)

    def test_cron_notifies_about_overdue_only_once(self) -> None:
        order = self._late_order(mechanic_id=self.mechanic.id)

        self.Order._cron_update_overdue()
        self.Order._cron_update_overdue()

        self.assertEqual(len(order.activity_ids), 1)
        self.assertEqual(self._messages(order).lower().count("overdue"), 1)

    def test_overdue_order_without_mechanic_gets_no_activity(self) -> None:
        order = self._late_order()

        self.Order._cron_update_overdue()

        self.assertTrue(order.is_overdue)
        self.assertFalse(order.activity_ids)

    @mute_logger("odoo.addons.car_service.models.car_service_order")
    def test_failure_of_one_order_does_not_block_the_others(self) -> None:
        first, second = self._late_order(), self._late_order()
        original = type(first)._notify_overdue

        def fail_for_first(orders: Any) -> None:
            if first in orders:
                raise RuntimeError("cannot notify")

            return original(orders)

        with patch.object(type(first), "_notify_overdue", autospec=True, side_effect=fail_for_first):
            self.Order._cron_update_overdue()

        self.assertFalse(first.is_overdue)
        self.assertTrue(second.is_overdue)
