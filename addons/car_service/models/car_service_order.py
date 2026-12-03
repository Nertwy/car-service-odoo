import logging
import threading
from datetime import timedelta
from typing import Any

from dateutil.relativedelta import relativedelta
from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.osv import expression

from ..enums import NotificationKind, ServiceOrderLineType, ServiceOrderState
from ..services import NotificationService

_logger = logging.getLogger(__name__)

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
OPEN_STATES: set[str] = {State.RECEIVED, State.DIAGNOSTICS, State.REPAIR}
DEFAULT_MAINTENANCE_MONTHS = 6
DEFAULT_REMINDER_DAYS_BEFORE = 14
DEFAULT_REMINDER_GRACE_DAYS = 60


class CarServiceOrder(models.Model):
    _name = "car.service.order"
    _description = "Service Order"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_received desc, name desc"
    _sql_constraints = [
        ("mileage_positive", "CHECK(mileage >= 0)", "Mileage cannot be negative."),
        (
            "deadline_after_received",
            "CHECK(date_deadline IS NULL OR date_deadline >= date_received)",
            "The deadline cannot be earlier than the received date.",
        ),
    ]

    name = fields.Char(
        string="Number",
        default="/",
        copy=False,
        readonly=True,
        index=True,
    )
    mileage = fields.Integer(string="Mileage")
    date_received = fields.Date(
        string="Received Date",
        default=fields.Date.context_today,
        required=True,
        index=True,
    )
    date_deadline = fields.Date(string="Deadline", tracking=True)
    date_delivered = fields.Date(string="Delivered Date", readonly=True, copy=False)
    complaint = fields.Text(string="Customer Complaint")
    state = fields.Selection(
        string="Status",
        selection=ServiceOrderState.selection(),
        default=ServiceOrderState.RECEIVED.value,
        required=True,
        copy=False,
        index=True,
        tracking=True,
    )
    is_overdue = fields.Boolean(
        string="Overdue",
        compute="_compute_is_overdue",
        store=True,
        index=True,
    )
    maintenance_due_date = fields.Date(
        string="Maintenance Due",
        compute="_compute_maintenance_due_date",
        store=True,
    )
    reminder_sent = fields.Boolean(string="Reminder Sent", default=False, copy=False)
    ready_notified = fields.Boolean(string="Ready Notice Sent", default=False, copy=False)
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
        tracking=True,
    )
    maintenance_lead_id = fields.Many2one(
        "crm.lead",
        string="Maintenance Lead",
        copy=False,
        readonly=True,
        ondelete="set null",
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

    @api.depends("vehicle_id")
    def _compute_partner_id(self) -> None:
        """Copy the vehicle owner at order time.

        Selling the vehicle then does not move its past orders to the new owner.
        """
        for order in self:
            order.partner_id = order.vehicle_id.owner_id

    @api.depends("date_deadline", "state")
    def _compute_is_overdue(self) -> None:
        """Flag open orders whose deadline has passed.

        The compute depends on fields, not on the clock, so it cannot notice that
        a deadline passed overnight: ``_cron_update_overdue`` catches those daily.
        """
        today = fields.Date.context_today(self)

        for order in self:
            order.is_overdue = bool(
                order.date_deadline and order.date_deadline < today and order.state in OPEN_STATES
            )

    @api.depends("date_delivered")
    def _compute_maintenance_due_date(self) -> None:
        """Set the date the next maintenance is due: delivery plus the configured months.

        The interval is read when the order is delivered or its delivery date changes,
        so a new interval applies to orders delivered afterwards.
        """
        months = self._get_int_param(
            "car_service.maintenance_interval_months", DEFAULT_MAINTENANCE_MONTHS, minimum=1
        )

        for order in self:
            order.maintenance_due_date = (
                order.date_delivered + relativedelta(months=months)
                if order.date_delivered
                else False
            )

    @api.model
    def _get_int_param(self, key: str, default: int, minimum: int = 0) -> int:
        """Read an integer system parameter, falling back when it is unset or unusable.

        Args:
            key: parameter name
            default: value used when the parameter is missing, not a number or too small
            minimum: smallest accepted value

        Returns:
            the parameter as an integer
        """
        value = self.env["ir.config_parameter"].sudo().get_param(key)

        try:
            number = int(value) if value else default
        except ValueError:
            return default

        return number if number >= minimum else default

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

        Raises:
            ValidationError: an earlier order has higher mileage, or a later one has lower
                mileage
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

        Args:
            vals_list: values of the orders to create

        Returns:
            created orders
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

        self.env.ref("car_service.ir_cron_notify_ready")._trigger()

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
        """Move every order in self to the target stage.

        Moves that ``ALLOWED_TRANSITIONS`` does not list are rejected.

        Args:
            target: stage to move to
            extra_vals: other values written together with the new stage

        Raises:
            UserError: an order cannot move to the target stage from its current one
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

        Args:
            vals: values to write

        Returns:
            True

        Raises:
            UserError: vals contains the stage
        """
        if "state" in vals:
            raise UserError(_("Use the stage buttons to change the status of an order."))

        return super().write(vals)

    @api.model
    def _cron_update_overdue(self) -> None:
        """Flag orders whose deadline passed since the last run and warn about them.

        Each order is announced once: it is picked up only while its flag is still
        off, then the chatter gets a note and the mechanic gets a to-do activity.
        An order that fails is logged and retried next run without blocking the rest.
        """
        today = fields.Date.context_today(self)
        newly_overdue = self.search(
            [
                ("state", "in", list(OPEN_STATES)),
                ("date_deadline", "<", today),
                ("is_overdue", "=", False),
            ]
        )

        for order in newly_overdue:
            try:
                with self.env.cr.savepoint():
                    order.write({"is_overdue": True})
                    order._notify_overdue()
            except Exception:
                _logger.exception("Overdue notice failed for order %s", order.name)

    def _notify_overdue(self) -> None:
        """Post the overdue note and give the mechanic a to-do, in the staff's language.

        The cron user speaks English, so the text uses the mechanic's language, or the
        company's when no mechanic is assigned.
        """
        for order in self:
            staff = order.with_context(
                lang=order.mechanic_id.lang or order.company_id.partner_id.lang or self.env.lang
            )

            order.message_post(
                body=staff.env._(
                    "Order %(order)s is overdue: the deadline was %(date)s.",
                    order=order.name,
                    date=order.date_deadline,
                ),
                message_type="notification",
                subtype_xmlid="mail.mt_note",
            )

            if order.mechanic_id:
                order.activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary=staff.env._("Overdue order"),
                    user_id=order.mechanic_id.id,
                )

    @api.model
    def _cron_create_maintenance_leads(self) -> None:
        """Create one CRM lead per delivered order whose maintenance is coming up.

        Orders are picked a few days before the due date, but not later than the
        grace period after it, so an upgrade does not mail customers about services
        from years ago. The lead and ``reminder_sent`` are committed before anything
        is sent to the customer: if sending later fails or the cron dies, the next
        run finds the flag set and cannot send the same reminder twice. One failing
        order is logged and retried next run without blocking the others.
        """
        today = fields.Date.context_today(self)
        days_before = self._get_int_param(
            "car_service.reminder_days_before", DEFAULT_REMINDER_DAYS_BEFORE
        )
        grace_days = self._get_int_param(
            "car_service.reminder_grace_days", DEFAULT_REMINDER_GRACE_DAYS
        )
        orders = self.search(
            [
                ("state", "=", State.DELIVERED.value),
                ("reminder_sent", "=", False),
                ("maintenance_due_date", "<=", today + timedelta(days=days_before)),
                ("maintenance_due_date", ">=", today - timedelta(days=grace_days)),
            ],
            order="date_delivered, id",
        )
        cron = self.env["ir.cron"]

        for done, order in enumerate(orders, start=1):
            self._remind_one(order)
            cron._notify_progress(done=done, remaining=len(orders) - done)

    def _remind_one(self, order: Any) -> None:
        """Create the lead for one order, then notify the customer.

        Each step is committed on its own, so a failure in the second never undoes
        the first and the flag set with the lead survives. Errors are logged, not
        raised, so one order cannot block the rest.

        Args:
            order: delivered order whose maintenance is due
        """
        lead = False
        try:
            with self.env.cr.savepoint():
                lead = order._create_maintenance_lead()
        except Exception:
            _logger.exception("Maintenance lead failed for order %s", order.name)
        self._commit_unless_testing()

        if not lead:
            return

        try:
            NotificationService(self.env).notify(order, lead)
        except Exception:
            _logger.exception("Maintenance reminder failed for order %s", order.name)
        self._commit_unless_testing()

    @api.model
    def _cron_notify_ready(self) -> None:
        """Tell customers their vehicle is ready, once per order.

        Runs soon after an order is marked done (the button schedules it) and on a
        short timer as a fallback. Sending happens here rather than in the button's
        request, so a slow or failing channel never blocks the mechanic, and the flag is
        committed before the first message goes out, so a retry cannot send it twice.
        Orders already delivered are skipped: the customer has the vehicle.
        """
        orders = self.search(
            [("state", "=", State.DONE.value), ("ready_notified", "=", False)],
            order="id",
        )

        for order in orders:
            order.ready_notified = True
            self._commit_unless_testing()

            try:
                NotificationService(self.env).notify(order, order, kind=NotificationKind.READY)
            except Exception:
                _logger.exception("Ready notice failed for order %s", order.name)
            self._commit_unless_testing()

    @api.model
    def _commit_unless_testing(self) -> None:
        """Commit the transaction, except under the test runner, which forbids it.

        Same check ``mail.mail`` uses before its own commit.
        """
        if not getattr(threading.current_thread(), "testing", False):
            self.env.cr.commit()

    def _create_maintenance_lead(self) -> Any:
        """Create the lead for one order and mark the order as reminded in the same step.

        An order the customer has outlived by a later visit gets no lead: it is
        only marked as handled.

        Returns:
            the new lead, or an empty recordset when the order was only marked
        """
        self.ensure_one()

        if self._has_later_visit():
            self.reminder_sent = True
            return self.env["crm.lead"]

        lead = self.env["crm.lead"].create(self._prepare_maintenance_lead_vals())
        self.write({"reminder_sent": True, "maintenance_lead_id": lead.id})

        return lead

    def _has_later_visit(self) -> bool:
        """Tell whether the vehicle came back after this order was delivered.

        Returns:
            True when a later order was delivered, or one is still in progress
        """
        self.ensure_one()

        delivered = self.date_delivered
        later_delivered = [
            ("state", "=", State.DELIVERED.value),
            "|",
            ("date_delivered", ">", delivered),
            "&",
            ("date_delivered", "=", delivered),
            ("id", ">", self.id),
        ]
        in_progress = [
            ("state", "in", [*OPEN_STATES, State.DONE.value]),
            ("date_received", ">=", delivered),
        ]

        return bool(
            self.search_count(
                [("vehicle_id", "=", self.vehicle_id.id), ("id", "!=", self.id)]
                + expression.OR([later_delivered, in_progress]),
                limit=1,
            )
        )

    def _prepare_maintenance_lead_vals(self) -> dict:
        """Build the lead values in the company's language, not the cron user's.

        Returns:
            values for ``crm.lead.create``
        """
        self.ensure_one()

        order = self.with_context(lang=self.company_id.partner_id.lang or self.env.lang)
        vehicle = order.vehicle_id
        summary = order.env._(
            "Last service: order %(order)s, delivered %(delivered)s. Maintenance due: %(due)s.",
            order=order.name,
            delivered=order.date_delivered,
            due=order.maintenance_due_date,
        )

        return {
            "name": order.env._("Maintenance due: %(plate)s", plate=vehicle.license_plate),
            "partner_id": order.partner_id.id,
            "phone": order.partner_id.mobile or order.partner_id.phone,
            "description": Markup("<p>%s</p>") % summary,
            "user_id": False,
        }
