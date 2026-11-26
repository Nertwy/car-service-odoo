from odoo import api, fields, models

from ..enums import ServiceOrderLineType


class CarServiceLine(models.Model):
    _name = "car.service.line"
    _description = "Service Order Line"

    order_id = fields.Many2one(
        "car.service.order",
        string="Order",
        required=True,
        ondelete="cascade",
        index=True,
    )
    line_type = fields.Selection(
        string="Type",
        selection=ServiceOrderLineType.selection(),
        required=True,
        default=ServiceOrderLineType.WORK.value,
    )
    name = fields.Char(string="Name", required=True)
    quantity = fields.Float(string="Quantity", default=1.0, digits=(12, 2))
    price_unit = fields.Monetary(string="Unit Price", currency_field="currency_id")
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        related="order_id.currency_id",
        readonly=True,
    )
    price_subtotal = fields.Monetary(
        string="Subtotal",
        compute="_compute_price_subtotal",
        store=True,
        currency_field="currency_id",
    )

    @api.depends("quantity", "price_unit")
    def _compute_price_subtotal(self) -> None:
        for line in self:
            line.price_subtotal = line.quantity * line.price_unit
