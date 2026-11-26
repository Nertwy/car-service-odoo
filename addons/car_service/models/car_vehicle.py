import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Ukrainian plates use only the Cyrillic letters that look like Latin ones,
# so a plate typed on a Ukrainian keyboard must match its Latin spelling.
CYRILLIC_TO_LATIN = str.maketrans("АВСЕНІКМОРТХ", "ABCEHIKMOPTX")
PLATE_SEPARATORS = re.compile(r"[\s\-]+")


def normalize_license_plate(value: str) -> str:
    """Return the canonical plate: upper case, Latin letters, no separators."""
    return PLATE_SEPARATORS.sub("", value).upper().translate(CYRILLIC_TO_LATIN)


class CarVehicle(models.Model):
    _name = "car.vehicle"
    _description = "Vehicle"
    _rec_name = "license_plate"
    _order = "license_plate"

    license_plate = fields.Char(string="License Plate", required=True)
    vin = fields.Char(string="VIN")
    brand = fields.Char(string="Brand")
    model = fields.Char(string="Model")
    year = fields.Integer(string="Year")
    owner_id = fields.Many2one(
        "res.partner",
        string="Owner",
        required=True,
        ondelete="restrict",
        index=True,
    )
    order_ids = fields.One2many(
        "car.service.order",
        "vehicle_id",
        string="Orders",
    )
    order_count = fields.Integer(string="Order Count", compute="_compute_order_count")

    _sql_constraints = [
        (
            "license_plate_uniq",
            "unique(license_plate)",
            "The license plate must be unique.",
        ),
        ("vin_uniq", "unique(vin)", "The VIN must be unique."),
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
                        "Year of manufacture must be between 1900 and %(max_year)s.",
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
        plate = vals.get("license_plate")
        if isinstance(plate, str):
            vals["license_plate"] = normalize_license_plate(plate) or False
        vin = vals.get("vin")
        if isinstance(vin, str):
            # Store an empty VIN as NULL: a unique index would otherwise
            # reject the second vehicle created without a VIN.
            vals["vin"] = vin.strip().upper() or False

    def action_view_orders(self) -> dict:
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Orders"),
            "res_model": "car.service.order",
            "view_mode": "list,form",
            "domain": [("vehicle_id", "=", self.id)],
            "context": {"default_vehicle_id": self.id},
        }
