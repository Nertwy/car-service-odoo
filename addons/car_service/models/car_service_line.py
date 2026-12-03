from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..enums import ServiceOrderLineType
from .car_service_order import LOCKED_STATES


class CarServiceLine(models.Model):
    _name = "car.service.line"
    _description = "Service Order Line"
    _sql_constraints = [
        ("quantity_positive", "CHECK(quantity > 0)", "Quantity must be greater than zero."),
        ("price_unit_positive", "CHECK(price_unit >= 0)", "Unit price cannot be negative."),
    ]

    line_type = fields.Selection(
        string="Type",
        selection=ServiceOrderLineType.selection(),
        required=True,
        default=ServiceOrderLineType.WORK.value,
    )
    name = fields.Char(string="Name", required=True)
    quantity = fields.Float(string="Quantity", default=1.0, digits=(12, 2))
    price_unit = fields.Monetary(string="Unit Price", currency_field="currency_id")
    price_subtotal = fields.Monetary(
        string="Subtotal",
        compute="_compute_price_subtotal",
        store=True,
        currency_field="currency_id",
    )

    order_id = fields.Many2one(
        "car.service.order",
        string="Order",
        required=True,
        ondelete="cascade",
        index=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        related="order_id.currency_id",
        readonly=True,
    )

    @api.depends("quantity", "price_unit")
    def _compute_price_subtotal(self) -> None:
        for line in self:
            line.price_subtotal = line.quantity * line.price_unit

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "CarServiceLine":
        lines = super().create(vals_list)
        lines._check_order_editable()

        return lines

    def write(self, vals: dict) -> bool:
        self._check_order_editable()
        result = super().write(vals)
        self._check_order_editable()

        return result

    def unlink(self) -> bool:
        self._check_order_editable()

        return super().unlink()

    def _check_order_editable(self) -> None:
        for order in self.order_id:
            if order.state in LOCKED_STATES:
                raise UserError(
                    _("Order %(order)s is closed: its lines cannot change.", order=order.name)
                )
