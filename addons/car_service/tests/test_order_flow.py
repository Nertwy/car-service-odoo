from typing import Any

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
