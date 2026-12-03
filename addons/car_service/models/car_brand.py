from typing import Any

from odoo import api, fields, models
from odoo.tools.sql import create_unique_index


class CarBrand(models.Model):
    _name = "car.brand"
    _description = "Vehicle Brand"
    _order = "name"

    name = fields.Char(string="Name", required=True)

    def init(self) -> None:
        """Forbid two brands whose names differ only by case.

        A plain unique constraint compares names exactly, so the index is built on
        lower(name). The database also settles the race between two users creating
        the same brand at once, which a Python check cannot.
        """
        create_unique_index(self.env.cr, "car_brand_name_lower_uniq", self._table, ["lower(name)"])

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> Any:
        for vals in vals_list:
            if isinstance(vals.get("name"), str):
                vals["name"] = vals["name"].strip()

        return super().create(vals_list)

    def write(self, vals: dict) -> bool:
        if isinstance(vals.get("name"), str):
            vals["name"] = vals["name"].strip()

        return super().write(vals)
