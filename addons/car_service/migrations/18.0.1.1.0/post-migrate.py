from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Share the order sequence between companies and normalize stored plates."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref("car_service.seq_car_service_order").company_id = False
    for vehicle in env["car.vehicle"].with_context(active_test=False).search([]):
        vehicle.write({"license_plate": vehicle.license_plate})
