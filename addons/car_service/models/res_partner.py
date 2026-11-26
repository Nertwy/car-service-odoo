from odoo import _, fields, models

CAR_SERVICE_STAFF = (
    "car_service.group_car_service_manager,car_service.group_car_service_mechanic,base.group_system"
)


class ResPartner(models.Model):
    _inherit = "res.partner"

    car_service_order_count = fields.Integer(
        string="Service Orders",
        compute="_compute_car_service_order_count",
        groups=CAR_SERVICE_STAFF,
    )

    def _compute_car_service_order_count(self) -> None:
        counts = dict(
            self.env["car.service.order"]._read_group(
                [("partner_id", "in", self.ids)], ["partner_id"], ["__count"]
            )
        )
        for partner in self:
            partner.car_service_order_count = counts.get(partner, 0)

    def action_view_car_service_orders(self) -> dict:
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Service Orders"),
            "res_model": "car.service.order",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
        }
