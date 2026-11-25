from odoo import api, fields, models


class CarServiceOrder(models.Model):
    _name = "car.service.order"
    _description = "Замовлення-наряд"
    _order = "date_received desc, name desc"

    name = fields.Char(
        string="Номер",
        default="/",
        copy=False,
        readonly=True,
        index=True,
    )
    vehicle_id = fields.Many2one(
        "car.vehicle",
        string="Автомобіль",
        required=True,
        ondelete="restrict",
        index=True,
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Власник",
        related="vehicle_id.owner_id",
        store=True,
        index=True,
    )
    mechanic_id = fields.Many2one(
        "res.users",
        string="Механік",
        domain=[("share", "=", False)],
        index=True,
    )
    mileage = fields.Integer(string="Пробіг")
    date_received = fields.Date(
        string="Дата приймання",
        default=fields.Date.context_today,
        required=True,
        index=True,
    )
    date_deadline = fields.Date(string="Термін")
    complaint = fields.Text(string="Скарга клієнта")
    state = fields.Selection(
        string="Статус",
        selection=[
            ("new", "Прийнято"),
            ("diagnostics", "Діагностика"),
            ("repair", "Ремонт"),
            ("done", "Готово"),
            ("delivered", "Видано"),
            ("cancelled", "Скасовано"),
        ],
        default="new",
        required=True,
        index=True,
    )
    line_ids = fields.One2many(
        "car.service.line",
        "order_id",
        string="Роботи та запчастини",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Компанія",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Валюта",
        related="company_id.currency_id",
    )

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "CarServiceOrder":
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = (
                    self.env["ir.sequence"].next_by_code("car.service.order") or "/"
                )
        return super().create(vals_list)
