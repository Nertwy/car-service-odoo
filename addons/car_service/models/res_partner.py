import re
from typing import Any

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..exceptions import ReminderError
from ..services import NotificationService
from ..utils import normalize_telegram_username

TELEGRAM_USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")


class ResPartner(models.Model):
    _inherit = "res.partner"

    car_service_order_count = fields.Integer(
        string="Service Orders",
        compute="_compute_car_service_order_count",
        groups="car_service.group_car_service_mechanic",
    )
    telegram_username = fields.Char(
        string="Telegram Username",
        groups="car_service.group_car_service_mechanic",
    )
    telegram_chat_id = fields.Char(
        string="Telegram Chat ID",
        copy=False,
        groups="car_service.group_car_service_mechanic",
    )
    telegram_link_code = fields.Char(
        string="Telegram Link Code",
        copy=False,
        index=True,
        groups="car_service.group_car_service_mechanic",
    )
    telegram_link = fields.Char(
        string="Telegram Link",
        copy=False,
        readonly=True,
        groups="car_service.group_car_service_mechanic",
    )

    reminder_channel_ids = fields.Many2many(
        "car.reminder.channel",
        string="Reminder Channels",
        groups="car_service.group_car_service_mechanic",
    )

    def _compute_car_service_order_count(self) -> None:
        counts = dict(
            self.env["car.service.order"]._read_group(
                [("partner_id", "in", self.ids)], ["partner_id"], ["__count"]
            )
        )

        for partner in self:
            partner.car_service_order_count = counts.get(partner, 0)

    @api.constrains("telegram_username")
    def _check_telegram_username(self) -> None:
        for partner in self:
            username = partner.telegram_username
            if username and not TELEGRAM_USERNAME.fullmatch(username):
                raise ValidationError(
                    _("The Telegram username must be 5-32 letters, digits or underscores.")
                )

    @api.model_create_multi
    def create(self, vals_list: list[dict]) -> Any:
        vals_list = [self._normalize_username_vals(vals) for vals in vals_list]

        return super().create(vals_list)

    def write(self, vals: dict) -> bool:
        """Normalize the Telegram username and forget the linked chat when it changes.

        A chat id belongs to the account that pressed Start in the bot, so it stays
        valid only while the username does.

        Args:
            vals: values to write

        Returns:
            True
        """
        if "telegram_username" in vals:
            vals = self._normalize_username_vals(vals)
            username = vals["telegram_username"]

            if "telegram_chat_id" not in vals:
                changed = self.filtered(lambda p: p.telegram_username != username)
                if changed:
                    super(ResPartner, changed).write({"telegram_chat_id": False})

        return super().write(vals)

    @api.model
    def _normalize_username_vals(self, vals: dict) -> dict:
        """Return vals with the Telegram username cleaned, False when it is empty.

        Args:
            vals: values passed to create or write

        Returns:
            a copy of vals; unchanged when it carries no username
        """
        username = vals.get("telegram_username")
        if not isinstance(username, str):
            return vals

        return {**vals, "telegram_username": normalize_telegram_username(username) or False}

    def action_view_car_service_orders(self) -> dict:
        self.ensure_one()

        return {
            "type": "ir.actions.act_window",
            "name": _("Service Orders"),
            "res_model": "car.service.order",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
        }

    def action_create_telegram_link(self) -> None:
        """Make a personal link the customer taps to connect Telegram.

        Raises:
            UserError: the bot is not configured or cannot be reached
        """
        self.ensure_one()

        NotificationService(self.env).create_telegram_link(self)

    def action_link_telegram(self) -> dict:
        """Look for the customer's chat with the bot by their username.

        Returns:
            client notification telling whether the chat was found
        """
        self.ensure_one()

        service = NotificationService(self.env)
        try:
            linked = service.link_telegram_chats(self)
        except ReminderError as exc:
            return self._notification(service.unreachable_note(exc), "danger")

        if linked:
            return self._notification(_("Telegram chat linked."), "success")

        return self._notification(
            _("No chat found. The customer must press Start in the bot first."), "warning"
        )

    @api.model
    def _notification(self, message: str, kind: str) -> dict:
        """Build a client action that shows a toast.

        Args:
            message: text to show
            kind: toast colour: success, warning or danger

        Returns:
            the client action
        """
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": message, "type": kind, "sticky": False},
        }
