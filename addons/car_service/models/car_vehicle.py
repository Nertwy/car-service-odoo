from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class CarVehicle(models.Model):
    _name = "car.vehicle"
    _description = "Автомобіль"
    _rec_name = "license_plate"
    _order = "license_plate"

    license_plate = fields.Char(string="Державний номер", required=True)
    vin = fields.Char(string="VIN")
    brand = fields.Char(string="Марка")
    model = fields.Char(string="Модель")
    year = fields.Integer(string="Рік")
    owner_id = fields.Many2one(
        "res.partner",
        string="Власник",
        required=True,
        ondelete="restrict",
        index=True,
    )
    order_ids = fields.One2many(
        "car.service.order",
        "vehicle_id",
        string="Замовлення",
    )
    order_count = fields.Integer(string="Кількість замовлень", compute="_compute_order_count")

    _sql_constraints = [
        (
            "license_plate_uniq",
            "unique(license_plate)",
            "Державний номер має бути унікальним.",
        ),
        ("vin_uniq", "unique(vin)", "VIN має бути унікальним."),
    ]

    @api.depends("order_ids")
    def _compute_order_count(self) -> None:
        for vehicle in self:
            vehicle.order_count = len(vehicle.order_ids)

    @api.constrains("year")
    def _check_year(self) -> None:
        max_year = fields.Date.today().year + 1
        for vehicle in self:
            if vehicle.year and not 1900 <= vehicle.year <= max_year:
                raise ValidationError(
                    _(
                        "Рік випуску має бути між 1900 та %(max_year)s.",
                        max_year=max_year,
                    )
                )

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "CarVehicle":
        for vals in vals_list:
            self._normalize_vals(vals)
        return super().create(vals_list)

    def write(self, vals: dict) -> bool:
        self._normalize_vals(vals)
        return super().write(vals)

    @api.model
    def _normalize_vals(self, vals: dict) -> None:
        for field_name in ("license_plate", "vin"):
            value = vals.get(field_name)
            if isinstance(value, str):
                # Store empty identifiers as NULL: a unique index would otherwise
                # reject the second vehicle created without a VIN.
                vals[field_name] = value.strip().upper() or False

    def action_view_orders(self) -> dict:
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Замовлення"),
            "res_model": "car.service.order",
            "view_mode": "list,form",
            "domain": [("vehicle_id", "=", self.id)],
            "context": {"default_vehicle_id": self.id},
        }
