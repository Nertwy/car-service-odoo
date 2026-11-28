from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError


@tagged("post_install", "-at_install")
class TestCarServiceModels(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.owner = cls.env["res.partner"].create({"name": "Test Owner"})
        cls.brand = cls.env["car.brand"].create({"name": "Testbrand"})
        cls.vehicle = cls.env["car.vehicle"].create(
            {
                "license_plate": " aa 1234 bb ",
                "vin": " vin123 ",
                "brand_id": cls.brand.id,
                "model": "Testmodel",
                "year": 2020,
                "owner_id": cls.owner.id,
            }
        )

    @mute_logger("odoo.sql_db")
    def test_brand_name_is_unique_ignoring_case(self) -> None:
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.env["car.brand"].create({"name": " TESTBRAND "})

    def test_brand_name_is_stripped(self) -> None:
        brand = self.env["car.brand"].create({"name": "  Zeta  "})

        self.assertEqual(brand.name, "Zeta")

    @mute_logger("odoo.sql_db")
    def test_brand_with_vehicles_cannot_be_deleted(self) -> None:
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.brand.unlink()

    def test_vehicle_brand_group_by(self) -> None:
        groups = self.env["car.vehicle"].read_group(
            [("id", "=", self.vehicle.id)], ["brand_id"], ["brand_id"]
        )

        self.assertEqual(groups[0]["brand_id"][0], self.brand.id)

    def test_vehicle_normalizes_identifiers(self) -> None:
        self.assertEqual(self.vehicle.license_plate, "AA1234BB")
        self.assertEqual(self.vehicle.vin, "VIN123")

    def test_license_plate_maps_cyrillic_to_latin(self) -> None:
        vehicle = self.env["car.vehicle"].create(
            {"license_plate": "ке-0001 ох", "owner_id": self.owner.id}
        )

        self.assertEqual(vehicle.license_plate, "KE0001OX")

    def test_vehicle_write_normalizes_identifiers(self) -> None:
        self.vehicle.write({"license_plate": " bb 0001 cc ", "vin": " vin999 "})

        self.assertEqual(self.vehicle.license_plate, "BB0001CC")
        self.assertEqual(self.vehicle.vin, "VIN999")

        self.vehicle.vin = "   "

        self.assertEqual(self.vehicle.vin, False)

    def test_empty_vin_is_repeatable(self) -> None:
        first = self.env["car.vehicle"].create(
            {"license_plate": "CC 0001 AA", "vin": "", "owner_id": self.owner.id}
        )
        second = self.env["car.vehicle"].create(
            {"license_plate": "CC 0002 AA", "vin": "  ", "owner_id": self.owner.id}
        )

        self.assertEqual(first.vin, False)
        self.assertEqual(second.vin, False)
        self.assertNotEqual(first, second)

    @mute_logger("odoo.sql_db")
    def test_license_plate_is_unique(self) -> None:
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.env["car.vehicle"].create(
                {"license_plate": "АА 1234 ВВ", "owner_id": self.owner.id}
            )

    def test_vehicle_order_count(self) -> None:
        self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})

        self.assertEqual(self.vehicle.order_count, 1)

    def test_order_gets_sequence_number(self) -> None:
        order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})

        self.assertNotEqual(order.name, "/")
        self.assertTrue(order.name.startswith("ЗН/"))

    def test_order_sequence_increments(self) -> None:
        first = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        second = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        first_number = int(first.name.rsplit("/", 1)[1])
        second_number = int(second.name.rsplit("/", 1)[1])

        self.assertEqual(second_number, first_number + 1)

    def test_order_uses_sequence_of_its_company(self) -> None:
        company = self.env["res.company"].create({"name": "Second Branch"})
        self.env["ir.sequence"].create(
            {
                "name": "Second Branch Orders",
                "code": "car.service.order",
                "prefix": "SB/",
                "padding": 4,
                "company_id": company.id,
            }
        )
        order = self.env["car.service.order"].create(
            {"vehicle_id": self.vehicle.id, "company_id": company.id}
        )

        self.assertTrue(order.name.startswith("SB/"))

    def test_company_without_own_sequence_uses_shared_one(self) -> None:
        company = self.env["res.company"].create({"name": "Third Branch"})
        order = self.env["car.service.order"].create(
            {"vehicle_id": self.vehicle.id, "company_id": company.id}
        )

        self.assertTrue(order.name.startswith("ЗН/"))

    def test_order_owner_comes_from_vehicle(self) -> None:
        order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})

        self.assertEqual(order.partner_id, self.owner)

    def test_order_keeps_owner_after_vehicle_is_sold(self) -> None:
        old_order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        buyer = self.env["res.partner"].create({"name": "Buyer"})

        self.vehicle.owner_id = buyer
        new_order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})

        self.assertEqual(old_order.partner_id, self.owner)
        self.assertEqual(new_order.partner_id, buyer)

    def test_line_subtotal(self) -> None:
        order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        line = self.env["car.service.line"].create(
            {
                "order_id": order.id,
                "name": "Oil change",
                "quantity": 2,
                "price_unit": 500.0,
            }
        )

        self.assertEqual(line.price_subtotal, 1000.0)

    def test_owner_history_stays_with_previous_owner(self) -> None:
        self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        buyer = self.env["res.partner"].create({"name": "Buyer"})
        self.vehicle.owner_id = buyer
        self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})

        self.assertEqual(self.owner.car_service_order_count, 1)
        self.assertEqual(buyer.car_service_order_count, 1)
        self.assertEqual(self.vehicle.order_count, 2)

        action = self.owner.action_view_car_service_orders()
        orders = self.env["car.service.order"].search(action["domain"])

        self.assertEqual(orders.partner_id, self.owner)

    def test_vehicle_is_found_by_plate_in_any_layout(self) -> None:
        found = self.env["car.vehicle"].name_search("аа 1234")

        self.assertEqual([vehicle_id for vehicle_id, _name in found], [self.vehicle.id])

    def test_copied_order_takes_current_owner(self) -> None:
        order = self.env["car.service.order"].create({"vehicle_id": self.vehicle.id})
        buyer = self.env["res.partner"].create({"name": "Buyer"})
        self.vehicle.owner_id = buyer

        self.assertEqual(order.copy().partner_id, buyer)

    def test_partner_form_opens_for_user_outside_car_service(self) -> None:
        user = self.env["res.users"].create(
            {
                "name": "Sales User",
                "login": "sales_user_no_car_service",
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        partner = self.owner.with_user(user)
        partner.get_views([(False, "form")])

        self.assertEqual(partner.read(["name"])[0]["name"], "Test Owner")

    def test_manager_inherits_mechanic_access(self) -> None:
        manager = self.env["res.users"].create(
            {
                "name": "Service Manager",
                "login": "car_service_manager_only",
                "groups_id": [(6, 0, [self.env.ref("car_service.group_car_service_manager").id])],
            }
        )

        self.assertTrue(manager.has_group("car_service.group_car_service_mechanic"))

        partner = self.owner.with_user(manager)

        self.assertEqual(partner.car_service_order_count, 0)

    def test_admin_is_car_service_manager(self) -> None:
        admin = self.env.ref("base.user_admin")

        self.assertTrue(admin.has_group("car_service.group_car_service_manager"))
