from typing import Any

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..enums import ServiceOrderLineType, ServiceOrderState

State = ServiceOrderState

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    State.RECEIVED: {State.DIAGNOSTICS, State.CANCELLED},
    State.DIAGNOSTICS: {State.REPAIR, State.CANCELLED},
    State.REPAIR: {State.DONE, State.CANCELLED},
    State.DONE: {State.DELIVERED, State.CANCELLED},
    State.DELIVERED: set(),
    State.CANCELLED: {State.RECEIVED},
}
LOCKED_STATES: set[str] = {State.DELIVERED, State.CANCELLED}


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
    partner_id = fields.Many2one(
        "res.partner",
        string="Owner",
        compute="_compute_partner_id",
        store=True,
        readonly=False,
        precompute=True,
        copy=False,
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
    date_delivered = fields.Date(string="Delivered Date", readonly=True, copy=False)
    complaint = fields.Text(string="Customer Complaint")
    state = fields.Selection(
        string="Status",
        selection=ServiceOrderState.selection(),
        default=ServiceOrderState.RECEIVED.value,
        required=True,
        copy=False,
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

    _sql_constraints = [
        ("mileage_positive", "CHECK(mileage >= 0)", "Mileage cannot be negative."),
        (
            "deadline_after_received",
            "CHECK(date_deadline IS NULL OR date_deadline >= date_received)",
            "The deadline cannot be earlier than the received date.",
        ),
    ]

    @api.depends("vehicle_id")
    def _compute_partner_id(self) -> None:
        """Copy the vehicle owner at order time, so selling the vehicle does not
        move its past orders to the new owner."""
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

    @api.constrains("mileage", "vehicle_id", "date_received", "state")
    def _check_mileage_not_rolled_back(self) -> None:
        """Keep mileage non-decreasing across the orders of one vehicle.

        Orders are ordered by received date, then by id. Cancelled orders and
        orders without mileage are ignored, so a typo in a cancelled order does
        not block later ones.

        :raise ValidationError: an earlier order has higher mileage, or a later
            one has lower mileage
        """
        for order in self:
            if not order.mileage or order.state == State.CANCELLED:
                continue
            others = [
                ("vehicle_id", "=", order.vehicle_id.id),
                ("id", "!=", order.id),
                ("state", "!=", State.CANCELLED.value),
                ("mileage", ">", 0),
            ]
            received = order.date_received
            earlier = [
                "|",
                ("date_received", "<", received),
                "&",
                ("date_received", "=", received),
                ("id", "<", order.id),
            ]
            later = [
                "|",
                ("date_received", ">", received),
                "&",
                ("date_received", "=", received),
                ("id", ">", order.id),
            ]
            if self.search_count(others + earlier + [("mileage", ">", order.mileage)], limit=1):
                raise ValidationError(
                    _(
                        "Mileage of order %(order)s is lower than in an earlier order "
                        "of vehicle %(vehicle)s.",
                        order=order.name,
                        vehicle=order.vehicle_id.display_name,
                    )
                )
            if self.search_count(others + later + [("mileage", "<", order.mileage)], limit=1):
                raise ValidationError(
                    _(
                        "Mileage of order %(order)s is higher than in a later order "
                        "of vehicle %(vehicle)s.",
                        order=order.name,
                        vehicle=order.vehicle_id.display_name,
                    )
                )

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> "CarServiceOrder":
        """Create orders, always starting them at the first stage.

        A stage given in the values or in a ``default_state`` context key is
        ignored, so no order can skip the checks of the stage buttons.

        :param vals_list: values of the orders to create
        :return: created orders
        """
        for vals in vals_list:
            vals["state"] = State.RECEIVED.value
            if vals.get("name", "/") == "/":
                company = self.env["res.company"].browse(vals.get("company_id")) or self.env.company
                vals["name"] = (
                    self.env["ir.sequence"].with_company(company).next_by_code("car.service.order")
                    or "/"
                )
        return super().create(vals_list)

    def action_start_diagnostics(self) -> None:
        self._check_mechanic_assigned()
        self._move_to(State.DIAGNOSTICS)

    def action_start_repair(self) -> None:
        self._check_mechanic_assigned()
        self._move_to(State.REPAIR)

    def action_mark_done(self) -> None:
        self._check_has_lines()
        self._move_to(State.DONE)

    def action_deliver(self) -> None:
        self._check_has_lines()
        self._move_to(State.DELIVERED, date_delivered=fields.Date.context_today(self))

    def action_cancel(self) -> None:
        self._move_to(State.CANCELLED)

    def action_reset_to_new(self) -> None:
        self._move_to(State.RECEIVED)

    def _check_mechanic_assigned(self) -> None:
        for order in self:
            if not order.mechanic_id:
                raise UserError(_("Assign a mechanic to order %(order)s first.", order=order.name))

    def _check_has_lines(self) -> None:
        for order in self:
            if not order.line_ids:
                raise UserError(_("Add work or parts to order %(order)s first.", order=order.name))

    def _move_to(self, target: ServiceOrderState, **extra_vals: Any) -> None:
        """Move every order in self to the target stage, rejecting moves that
        ALLOWED_TRANSITIONS does not list.

        :param target: stage to move to
        :param extra_vals: other values written together with the new stage
        """
        labels = dict(self._fields["state"]._description_selection(self.env))
        for order in self:
            if target not in ALLOWED_TRANSITIONS[order.state]:
                raise UserError(
                    _(
                        "Order %(order)s cannot move from %(current)s to %(target)s.",
                        order=order.name,
                        current=labels[order.state],
                        target=labels[target],
                    )
                )
        super().write({"state": target.value, **extra_vals})

    def write(self, vals: dict) -> bool:
        """Write values, refusing any direct change of the stage.

        The stage moves only through ``_move_to``, which skips this method, so a
        client cannot lift the restriction by passing a context key.

        :param vals: values to write
        :return: True
        :raise UserError: vals contains the stage
        """
        if "state" in vals:
            raise UserError(_("Use the stage buttons to change the status of an order."))
        return super().write(vals)
