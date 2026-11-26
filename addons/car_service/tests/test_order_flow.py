from typing import Any

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestServiceOrderFlow(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.owner = cls.env["res.partner"].create({"name": "Flow Owner"})
        cls.vehicle = cls.env["car.vehicle"].create(
            {"license_plate": "KA 0001 AA", "owner_id": cls.owner.id}
        )
        cls.mechanic = cls.env["res.users"].create(
            {"name": "Flow Mechanic", "login": "flow_mechanic"}
        )

    def _create_order(self, **vals: Any) -> Any:
        return self.env["car.service.order"].create({"vehicle_id": self.vehicle.id, **vals})

    def test_order_totals_split_work_and_parts(self) -> None:
        order = self._create_order(
            line_ids=[
                (0, 0, {"line_type": "work", "name": "Diagnostics", "price_unit": 400.0}),
                (0, 0, {"line_type": "work", "name": "Oil change", "price_unit": 300.0}),
                (0, 0, {"line_type": "part", "name": "Oil 5L", "quantity": 2, "price_unit": 750.0}),
            ]
        )
        self.assertEqual(order.amount_work, 700.0)
        self.assertEqual(order.amount_parts, 1500.0)
        self.assertEqual(order.amount_total, 2200.0)

    def _create_ready_order(self) -> Any:
        return self._create_order(
            mechanic_id=self.mechanic.id,
            line_ids=[(0, 0, {"name": "Oil change", "price_unit": 300.0})],
        )

    def test_order_goes_through_stages_to_delivery(self) -> None:
        order = self._create_ready_order()

        order.action_start_diagnostics()
        self.assertEqual(order.state, "diagnostics")
        order.action_start_repair()
        self.assertEqual(order.state, "repair")
        order.action_mark_done()
        self.assertEqual(order.state, "done")
        self.assertFalse(order.date_delivered)
        order.action_deliver()
        self.assertEqual(order.state, "delivered")
        self.assertEqual(order.date_delivered, fields.Date.context_today(order))

    def test_order_cannot_skip_a_stage(self) -> None:
        order = self._create_ready_order()
        with self.assertRaises(UserError):
            order.action_start_repair()
        with self.assertRaises(UserError):
            order.action_deliver()
        self.assertEqual(order.state, "new")

    def test_cancelled_order_can_be_reopened(self) -> None:
        order = self._create_ready_order()
        order.action_start_diagnostics()

        order.action_cancel()
        self.assertEqual(order.state, "cancelled")
        order.action_reset_to_new()
        self.assertEqual(order.state, "new")

    def test_delivered_order_cannot_be_cancelled(self) -> None:
        order = self._create_ready_order()
        self._deliver(order)

        with self.assertRaises(UserError):
            order.action_cancel()
        self.assertEqual(order.state, "delivered")

    def test_work_cannot_start_without_mechanic(self) -> None:
        order = self._create_order()
        with self.assertRaises(UserError):
            order.action_start_diagnostics()
        self.assertEqual(order.state, "new")

    def test_order_without_lines_cannot_be_done(self) -> None:
        order = self._create_order(mechanic_id=self.mechanic.id)
        order.action_start_diagnostics()
        order.action_start_repair()
        with self.assertRaises(UserError):
            order.action_mark_done()
        self.assertEqual(order.state, "repair")

    def _deliver(self, order: Any) -> None:
        for action in ("start_diagnostics", "start_repair", "mark_done", "deliver"):
            getattr(order, f"action_{action}")()

    def test_lines_of_delivered_order_are_locked(self) -> None:
        order = self._create_ready_order()
        self._deliver(order)
        line = order.line_ids

        with self.assertRaises(UserError):
            line.price_unit = 1.0
        with self.assertRaises(UserError):
            line.unlink()
        with self.assertRaises(UserError):
            self.env["car.service.line"].create({"order_id": order.id, "name": "Extra"})
        self.assertEqual(order.amount_total, 300.0)

    def test_lines_of_cancelled_order_unlock_after_reopening(self) -> None:
        order = self._create_ready_order()
        order.action_cancel()
        with self.assertRaises(UserError):
            order.line_ids.price_unit = 1.0

        order.action_reset_to_new()
        order.line_ids.price_unit = 350.0
        self.assertEqual(order.amount_total, 350.0)
