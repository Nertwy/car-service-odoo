from typing import Any

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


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

    @mute_logger("odoo.sql_db")
    def test_invalid_numbers_and_dates_are_rejected(self) -> None:
        order = self._create_order(date_received="2026-11-20")
        invalid_writes = [
            (order, {"mileage": -1}),
            (order, {"date_deadline": "2026-11-19"}),
        ]
        line = self.env["car.service.line"].create({"order_id": order.id, "name": "Brakes"})
        invalid_writes += [
            (line, {"quantity": 0}),
            (line, {"price_unit": -10.0}),
        ]

        for record, vals in invalid_writes:
            with self.subTest(vals=vals), self.assertRaises(IntegrityError):
                with self.env.cr.savepoint():
                    record.write(vals)
                    record.flush_recordset()

    def test_mileage_cannot_drop_below_earlier_order(self) -> None:
        self._create_order(date_received="2026-10-01", mileage=50000)

        with self.assertRaises(ValidationError):
            self._create_order(date_received="2026-11-01", mileage=49000)

        later = self._create_order(date_received="2026-11-01", mileage=51000)

        self.assertEqual(later.mileage, 51000)

    def test_earlier_order_cannot_exceed_later_mileage(self) -> None:
        earlier = self._create_order(date_received="2026-10-01", mileage=50000)
        self._create_order(date_received="2026-11-01", mileage=51000)

        with self.assertRaises(ValidationError):
            earlier.mileage = 52000

    def test_cancelled_order_mileage_is_ignored(self) -> None:
        typo = self._create_order(date_received="2026-10-01", mileage=500000)

        typo.action_cancel()
        order = self._create_order(date_received="2026-11-01", mileage=50000)

        self.assertEqual(order.mileage, 50000)

    def test_state_cannot_be_written_directly(self) -> None:
        order = self._create_ready_order()

        with self.assertRaises(UserError):
            order.write({"state": "delivered"})
        self.assertEqual(order.state, "new")

    def test_state_cannot_be_forced_through_context(self) -> None:
        order = self._create_ready_order()

        with self.assertRaises(UserError):
            order.with_context(car_service_stage_move=True).write({"state": "delivered"})
        self.assertEqual(order.state, "new")

    def test_new_order_always_starts_as_received(self) -> None:
        order = self._create_order(state="delivered")

        self.assertEqual(order.state, "new")

        order = (
            self.env["car.service.order"]
            .with_context(default_state="done")
            .create({"vehicle_id": self.vehicle.id})
        )

        self.assertEqual(order.state, "new")

    def test_copy_of_closed_order_starts_as_received(self) -> None:
        order = self._create_ready_order()

        order.action_cancel()
        copy = order.copy()

        self.assertEqual(copy.state, "new")
        self.assertFalse(copy.date_delivered)

    def test_line_cannot_move_into_closed_order(self) -> None:
        closed = self._create_ready_order()

        closed.action_cancel()
        line = self._create_ready_order().line_ids

        with self.assertRaises(UserError):
            line.order_id = closed

    def test_order_without_lines_cannot_be_delivered(self) -> None:
        order = self._create_ready_order()

        for action in ("start_diagnostics", "start_repair", "mark_done"):
            getattr(order, f"action_{action}")()
        order.line_ids.unlink()

        with self.assertRaises(UserError):
            order.action_deliver()
        self.assertEqual(order.state, "done")
