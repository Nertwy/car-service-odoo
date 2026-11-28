import re
from typing import Any

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..exceptions import ReminderError

TELEGRAM_USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")


def normalize_telegram_username(value: str) -> str:
    """Return a Telegram username without spaces and the leading ``@``.

    Args:
        value: username as the user typed it

    Returns:
        bare username, empty if the input held only spaces or ``@``
    """
    return value.strip().lstrip("@").strip()


class ResPartner(models.Model):
    _inherit = "res.partner"

    car_service_order_count = fields.Integer(
        string="Service Orders",
        compute="_compute_car_service_order_count",
        groups="car_service.group_car_service_mechanic",
    )
    reminder_channel_ids = fields.Many2many(
        "car.reminder.channel",
        string="Reminder Channels",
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
        for vals in vals_list:
            if isinstance(vals.get("telegram_username"), str):
                vals["telegram_username"] = (
                    normalize_telegram_username(vals["telegram_username"]) or False
                )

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
            raw = vals["telegram_username"]
            username = (normalize_telegram_username(raw) if isinstance(raw, str) else raw) or False
            vals = {**vals, "telegram_username": username}

            if "telegram_chat_id" not in vals:
                changed = self.filtered(lambda p: p.telegram_username != username)
                if changed:
                    super(ResPartner, changed).write({"telegram_chat_id": False})

        return super().write(vals)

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

        self.env["car.reminder.service"].create_telegram_link(self)

    def action_link_telegram(self) -> dict:
        """Look for the customer's chat with the bot by their username.

        Returns:
            client notification telling whether the chat was found
        """
        self.ensure_one()

        try:
            linked = self.env["car.reminder.service"].link_telegram_chats(self)
        except ReminderError as exc:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "message": self.env["car.reminder.service"].unreachable_note(exc),
                    "type": "danger",
                    "sticky": False,
                },
            }

        if linked:
            message, kind = _("Telegram chat linked."), "success"
        else:
            message, kind = (
                _("No chat found. The customer must press Start in the bot first."),
                "warning",
            )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": message, "type": kind, "sticky": False},
        }
