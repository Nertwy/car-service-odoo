import re
from typing import Any

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

CYRILLIC_TO_LATIN = str.maketrans("АВСЕНІКМОРТХ", "ABCEHIKMOPTX")
PLATE_SEPARATORS = re.compile(r"[\s\-]+")


def normalize_license_plate(value: str) -> str:
    """Return the canonical plate: upper case, Latin letters, no spaces or dashes.

    Ukrainian plates use only Cyrillic letters that look like Latin ones, so the
    same plate typed in either layout must produce one value.

    Args:
        value: plate as the user typed it

    Returns:
        normalized plate, empty if the input held only separators
    """
    return PLATE_SEPARATORS.sub("", value).upper().translate(CYRILLIC_TO_LATIN)


class CarVehicle(models.Model):
    _name = "car.vehicle"
    _description = "Vehicle"
    _rec_name = "license_plate"
    _order = "license_plate"

    license_plate = fields.Char(string="License Plate", required=True)
    vin = fields.Char(string="VIN")
    brand_id = fields.Many2one(
        "car.brand",
        string="Brand",
        ondelete="restrict",
        index=True,
    )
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

    @api.model
    def _search_display_name(self, operator: str, value: Any) -> Any:
        """Match plates typed in either keyboard layout and with any spacing.

        Args:
            operator: domain operator applied to the display name
            value: searched text, or a list of texts for 'in' operators

        Returns:
            domain on the license plate
        """
        if isinstance(value, str):
            value = normalize_license_plate(value)
        elif isinstance(value, list | tuple):
            value = [normalize_license_plate(v) if isinstance(v, str) else v for v in value]

        return super()._search_display_name(operator, value)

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
        """Normalize the plate and VIN in vals in place before they are stored.

        An empty VIN becomes False (NULL), otherwise the unique index would reject
        the second vehicle without a VIN.

        Args:
            vals: values passed to create or write
        """
        plate = vals.get("license_plate")
        if isinstance(plate, str):
            vals["license_plate"] = normalize_license_plate(plate) or False

        vin = vals.get("vin")
        if isinstance(vin, str):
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
