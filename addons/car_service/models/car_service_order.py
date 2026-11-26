from odoo import api, fields, models

from ..enums import ServiceOrderLineType, ServiceOrderState


class CarServiceOrder(models.Model):
    _name = "car.service.order"
    _description = "Service Order"
    _order = "date_received desc, name desc"

    name = fields.Char(
        string="Number",
        default="/",
        copy=False,
        readonly=True,
        index=True,
    )
    vehicle_id = fields.Many2one(
        "car.vehicle",
        string="Vehicle",
        required=True,
        ondelete="restrict",
        index=True,
    )
    # Snapshot of the owner at order time: selling the vehicle must not
    # reassign its past orders to the new owner.
    partner_id = fields.Many2one(
        "res.partner",
        string="Owner",
        compute="_compute_partner_id",
        store=True,
        readonly=False,
        precompute=True,
        index=True,
    )
    mechanic_id = fields.Many2one(
        "res.users",
        string="Mechanic",
        domain=[("share", "=", False)],
        index=True,
    )
    mileage = fields.Integer(string="Mileage")
    date_received = fields.Date(
        string="Received Date",
        default=fields.Date.context_today,
        required=True,
        index=True,
    )
    date_deadline = fields.Date(string="Deadline")
    complaint = fields.Text(string="Customer Complaint")
    state = fields.Selection(
        string="Status",
        selection=ServiceOrderState.selection(),
        default=ServiceOrderState.RECEIVED.value,
        required=True,
        index=True,
    )
    line_ids = fields.One2many(
        "car.service.line",
        "order_id",
        string="Lines",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Currency",
        related="company_id.currency_id",
    )
    amount_work = fields.Monetary(
        string="Work",
        compute="_compute_amounts",
        store=True,
        currency_field="currency_id",
    )
    amount_parts = fields.Monetary(
        string="Parts",
        compute="_compute_amounts",
        store=True,
        currency_field="currency_id",
    )
    amount_total = fields.Monetary(
        string="Total",
        compute="_compute_amounts",
        store=True,
        currency_field="currency_id",
    )

    @api.depends("vehicle_id")
    def _compute_partner_id(self) -> None:
        for order in self:
            order.partner_id = order.vehicle_id.owner_id

    @api.depends("line_ids.line_type", "line_ids.price_subtotal")
    def _compute_amounts(self) -> None:
        for order in self:
            work_lines = order.line_ids.filtered(
                lambda line: line.line_type == ServiceOrderLineType.WORK
            )
            order.amount_work = sum(work_lines.mapped("price_subtotal"))
            order.amount_parts = sum((order.line_ids - work_lines).mapped("price_subtotal"))
            order.amount_total = order.amount_work + order.amount_parts

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "CarServiceOrder":
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                # next_by_code picks the sequence of env.company, so switch to the
                # order's company before drawing a number.
                company = self.env["res.company"].browse(vals.get("company_id")) or self.env.company
                vals["name"] = (
                    self.env["ir.sequence"]
                    .with_company(company)
                    .next_by_code("car.service.order")
                    or "/"
                )
        return super().create(vals_list)
