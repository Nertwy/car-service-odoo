from odoo import api, fields, models


class CarServiceLine(models.Model):
    _name = "car.service.line"
    _description = "Рядок замовлення-наряду"

    order_id = fields.Many2one(
        "car.service.order",
        string="Замовлення",
        required=True,
        ondelete="cascade",
        index=True,
    )
    line_type = fields.Selection(
        string="Тип",
        selection=[
            ("work", "Робота"),
            ("part", "Запчастина"),
        ],
        required=True,
        default="work",
    )
    name = fields.Char(string="Назва", required=True)
    quantity = fields.Float(string="Кількість", default=1.0, digits=(12, 2))
    price_unit = fields.Monetary(string="Ціна", currency_field="currency_id")
    currency_id = fields.Many2one(
        "res.currency",
        string="Валюта",
        related="order_id.currency_id",
        readonly=True,
    )
    price_subtotal = fields.Monetary(
        string="Сума",
        compute="_compute_price_subtotal",
        store=True,
        currency_field="currency_id",
    )

    @api.depends("quantity", "price_unit")
    def _compute_price_subtotal(self) -> None:
        for line in self:
            line.price_subtotal = line.quantity * line.price_unit
