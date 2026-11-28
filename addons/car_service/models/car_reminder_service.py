import logging
import os
import secrets
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import requests
from markupsafe import Markup, escape
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..enums import ReminderChannel
from ..utils import normalize_phone

_logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
TELEGRAM_START_LINK = "https://t.me/{bot}?start={code}"
WHATSAPP_API = "https://graph.facebook.com/v21.0/{phone_number_id}/messages"
WHATSAPP_LINK = "https://wa.me/{number}?text={text}"
REQUEST_TIMEOUT = 10
TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
KIND_MAINTENANCE = "maintenance"
KIND_READY = "ready"
Result = tuple[bool, Any]


class ReminderError(Exception):
    """The external service could not be reached.

    The message is only the class name of the network error, safe to show to CRM users.
    """


def post_json(url: str, **kwargs: Any) -> Any:
    """POST to an external API without leaking the URL on failure.

    Telegram keeps the bot token inside the URL, and ``requests`` repeats the URL in
    its error text. Any network error is replaced by a message with only the error
    class, and the original exception is dropped from the traceback too.

    :param url: endpoint to call
    :param kwargs: extra arguments for ``requests.post``
    :return: the HTTP response
    :raise ReminderError: the request could not be completed
    """
    try:
        return requests.post(url, timeout=REQUEST_TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise ReminderError(type(exc).__name__) from None


class CarReminderService(models.AbstractModel):
    _name = "car.reminder.service"
    _description = "Customer Notification Delivery"

    @api.model
    def notify(self, order: Any, target: Any, kind: str = KIND_MAINTENANCE) -> None:
        """Send a notification through every channel the customer chose.

        A failing channel never stops the others: its error becomes a line in the
        report posted on ``target``, so the staff see what did not reach the customer.
        The calendar channel only makes sense for a maintenance date, so a ready
        notice skips it.

        :param order: service order the notification is about
        :param target: record whose chatter receives the delivery report
        :param kind: ``maintenance`` for a maintenance reminder, ``ready`` for a finished vehicle
        """
        partner = order.partner_id.sudo()
        channels = partner.reminder_channel_ids
        if kind == KIND_READY:
            channels = channels.filtered(lambda c: c.code != ReminderChannel.CALENDAR.value)
        if not channels:
            return
        service = self.with_context(lang=order.company_id.partner_id.lang or self.env.lang)
        report = Markup("")
        for channel in channels:
            handler = getattr(service, f"_send_{channel.code}")
            try:
                with self.env.cr.savepoint():
                    ok, note = handler(order, kind)
            except ReminderError as exc:
                _logger.warning(
                    "Channel %s unreachable for order %s: %s", channel.code, order.name, exc
                )
                ok, note = False, service._unreachable_note(exc)
            except Exception:
                _logger.exception("Channel %s failed for order %s", channel.code, order.name)
                ok, note = False, _("Unexpected error, see the server log.")
            icon = "✅" if ok else "⚠️"
            report += Markup("<li>%s <b>%s</b>: %s</li>") % (icon, channel.name, note)
        heading = (
            service.env._("Vehicle ready notification delivery:")
            if kind == KIND_READY
            else service.env._("Maintenance reminder delivery:")
        )
        target.message_post(
            body=Markup("<p>%s</p><ul>%s</ul>") % (heading, report),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

    @api.model
    def link_telegram_chats(self, partners: Any = None) -> int:
        """Bind customers to their Telegram chat with the bot.

        A bot can write only to a user who pressed Start in it, and Telegram then
        reports that user's chat id in the bot's updates. A ``/start <code>`` message
        matches the partner whose personal link carried that code; otherwise the
        sender's username is matched to the partner's, ignoring case. Only private
        chats are bound, so a message in a group never makes reminders go to the group.

        :param partners: partners to look for; by default every partner still waiting
            for a link code or a chat
        :return: number of partners that got a chat id
        """
        token = self._telegram_token()
        if partners is None:
            partners = self.env["res.partner"].search(
                [
                    "|",
                    ("telegram_link_code", "!=", False),
                    "&",
                    ("telegram_username", "!=", False),
                    ("telegram_chat_id", "=", False),
                ]
            )
        partners = partners.sudo().filtered(lambda p: not p.telegram_chat_id)
        if not token or not partners:
            return 0
        by_code = {p.telegram_link_code: p for p in partners if p.telegram_link_code}
        by_name = {p.telegram_username.lower(): p for p in partners if p.telegram_username}
        response = post_json(
            TELEGRAM_API.format(token=token, method="getUpdates"),
            json={"allowed_updates": ["message"]},
        )
        if not response.ok:
            return 0
        linked = 0
        for update in response.json().get("result", []):
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            if chat.get("type") != "private" or not chat.get("id"):
                continue
            text = (message.get("text") or "").strip()
            username = ((message.get("from") or {}).get("username") or "").lower()
            code = text.removeprefix("/start ").strip() if text.startswith("/start ") else ""
            partner = by_code.get(code) or by_name.get(username)
            if partner and not partner.telegram_chat_id:
                self._link_telegram_chat(partner, str(chat["id"]), token)
                linked += 1
        return linked

    @api.model
    def _link_telegram_chat(self, partner: Any, chat_id: str, token: str) -> None:
        """Store the chat, drop the one-time link and greet the customer.

        :param partner: partner who opened the bot
        :param chat_id: id of the private chat
        :param token: bot token
        """
        partner.write(
            {"telegram_chat_id": chat_id, "telegram_link_code": False, "telegram_link": False}
        )
        lang = partner.lang or self.env.company.partner_id.lang or self.env.lang
        text = self.with_context(lang=lang).env._(
            "Telegram is connected. We will message you here about your vehicle."
        )
        try:
            post_json(
                TELEGRAM_API.format(token=token, method="sendMessage"),
                json={"chat_id": chat_id, "text": text},
            )
        except ReminderError as exc:
            _logger.warning("Telegram greeting for partner %s failed: %s", partner.id, exc)

    @api.model
    def _cron_link_telegram(self) -> None:
        """Poll the bot so customers who tapped their link get bound within a minute."""
        try:
            self.link_telegram_chats()
        except ReminderError as exc:
            _logger.warning("Telegram link polling failed: %s", exc)

    @api.model
    def create_telegram_link(self, partner: Any) -> str:
        """Give the partner a one-time ``t.me`` link that connects their chat.

        The link carries a random code. When the customer taps it and presses Start,
        the bot receives ``/start <code>`` and ``link_telegram_chats`` binds the chat,
        so no username has to be typed in.

        :param partner: customer to connect
        :return: the link to hand to the customer
        :raise UserError: the bot is not configured or Telegram cannot be reached
        """
        token = self._telegram_token()
        if not token:
            raise UserError(_("The Telegram bot is not configured."))
        try:
            response = post_json(TELEGRAM_API.format(token=token, method="getMe"))
        except ReminderError as exc:
            raise UserError(self._unreachable_note(exc)) from None
        bot = (response.json().get("result") or {}).get("username")
        if not (response.ok and bot):
            raise UserError(_("Telegram did not return the bot name. Check the bot token."))
        code = secrets.token_urlsafe(8)
        link = TELEGRAM_START_LINK.format(bot=bot, code=code)
        partner.sudo().write({"telegram_link_code": code, "telegram_link": link})
        return link

    @api.model
    def _telegram_token(self) -> str:
        """Return the Telegram bot token, kept out of the repository.

        The ``car_service.telegram_bot_token`` system parameter wins when set, so a
        token can be changed from the interface; otherwise the ``TELEGRAM_BOT_TOKEN``
        variable from the ignored ``.env`` file is used.

        :return: the token, empty if neither source has one
        """
        return self._param("car_service.telegram_bot_token") or os.environ.get(
            TELEGRAM_TOKEN_ENV, ""
        )

    @api.model
    def _unreachable_note(self, error: ReminderError) -> str:
        """Describe a network failure for the delivery report.

        :param error: failure raised by ``post_json``
        :return: translated note naming only the kind of error
        """
        return _("The service is unreachable (%(kind)s).", kind=str(error))

    @api.model
    def _param(self, key: str) -> str:
        """Read a system parameter, where the API keys live instead of in code.

        :param key: parameter name
        :return: its value, empty if it is not set
        """
        return self.env["ir.config_parameter"].sudo().get_param(key, "") or ""

    @api.model
    def _customer_env(self, order: Any) -> Any:
        """Give the environment in the customer's language for text the customer reads.

        The delivery report is for the staff and uses the company language, so only the
        message itself, the email subject and the calendar event follow the customer.

        :param order: order whose customer is addressed
        :return: environment whose ``_`` translates into the customer's language
        """
        partner = order.partner_id
        lang = partner.lang or order.company_id.partner_id.lang or self.env.lang
        return self.with_context(lang=lang).env

    @api.model
    def _vehicle_label(self, order: Any) -> str:
        vehicle = order.vehicle_id
        name = " ".join(filter(None, [vehicle.brand_id.name, vehicle.model]))
        return f"{name} ({vehicle.license_plate})" if name else vehicle.license_plate

    @api.model
    def _message_text(self, order: Any, kind: str) -> str:
        """Compose the plain-text message every channel sends.

        :param order: order the message is about
        :param kind: ``maintenance`` or ``ready``
        :return: message in the customer's language
        """
        env = self._customer_env(order)
        if kind == KIND_READY:
            return env._(
                "Hello, %(name)s! Your vehicle %(vehicle)s is ready. You can pick it up.",
                name=order.partner_id.name,
                vehicle=self._vehicle_label(order),
            )
        return env._(
            "Hello, %(name)s! Your vehicle %(vehicle)s is due for maintenance on %(date)s. "
            "Call us to book a visit.",
            name=order.partner_id.name,
            vehicle=self._vehicle_label(order),
            date=fields.Date.to_string(order.maintenance_due_date),
        )

    @api.model
    def _message_subject(self, order: Any, kind: str) -> str:
        """Compose the email subject in the customer's language.

        :param order: order the message is about
        :param kind: ``maintenance`` or ``ready``
        :return: subject line
        """
        env = self._customer_env(order)
        vehicle = self._vehicle_label(order)
        if kind == KIND_READY:
            return env._("Your vehicle is ready: %(vehicle)s", vehicle=vehicle)
        return env._("Time for maintenance: %(vehicle)s", vehicle=vehicle)

    @api.model
    def _send_email(self, order: Any, kind: str) -> Result:
        partner = order.partner_id.sudo()
        if not partner.email:
            return False, _("The customer has no email address.")
        mail = (
            self.env["mail.mail"]
            .sudo()
            .create(
                {
                    "subject": self._message_subject(order, kind),
                    "email_from": order.company_id.partner_id.email_formatted or False,
                    "body_html": Markup("<p>%s</p>") % self._message_text(order, kind),
                    "email_to": partner.email,
                }
            )
        )
        mail.send(raise_exception=False)
        if mail.state == "sent":
            return True, _("Email sent to %(email)s.", email=partner.email)
        if mail.state == "exception":
            return False, _(
                "Email could not be sent: %(reason)s", reason=mail.failure_reason or "?"
            )
        return True, _("Email queued for %(email)s.", email=partner.email)

    @api.model
    def _send_calendar(self, order: Any, kind: str) -> Result:
        """Invite the customer to an all-day event on the maintenance date.

        Odoo mails the invitation with an ICS file, which phone calendars import,
        so the customer needs an email address even though this is not the email channel.
        Odoo sends no invitation for an event in the past, so a maintenance date that
        has already passed moves the event to tomorrow.

        :param order: delivered order the reminder is about
        :param kind: message kind, always ``maintenance`` for this channel
        :return: success flag and a note for the delivery report
        """
        partner = order.partner_id.sudo()
        if not partner.email:
            return False, _(
                "The customer has no email address, so no calendar invitation can be sent."
            )
        due = max(order.maintenance_due_date, fields.Date.context_today(self) + timedelta(days=1))
        self.env["calendar.event"].sudo().create(
            {
                "name": self._customer_env(order)._(
                    "Maintenance: %(vehicle)s", vehicle=self._vehicle_label(order)
                ),
                "allday": True,
                "start_date": due,
                "stop_date": due,
                "partner_ids": [(4, partner.id)],
                "alarm_ids": [(4, self.env.ref("calendar.alarm_notif_5").id)],
                "description": self._message_text(order, kind),
            }
        )
        return True, _("Calendar invitation sent to %(email)s.", email=partner.email)

    @api.model
    def _send_telegram(self, order: Any, kind: str) -> Result:
        token = self._telegram_token()
        if not token:
            return False, _("The Telegram bot is not configured.")
        partner = order.partner_id.sudo()
        has_way_to_link = partner.telegram_username or partner.telegram_link_code
        if not partner.telegram_chat_id and not has_way_to_link:
            return False, _("The customer has not connected Telegram.")
        if not partner.telegram_chat_id:
            self.link_telegram_chats(partner)
        if not partner.telegram_chat_id:
            return False, _("The customer has not pressed Start in the bot yet.")
        response = post_json(
            TELEGRAM_API.format(token=token, method="sendMessage"),
            json={"chat_id": partner.telegram_chat_id, "text": self._message_text(order, kind)},
        )
        if response.ok and response.json().get("ok"):
            return True, _("Message sent.")
        return False, _("Telegram refused the message: %(error)s", error=response.text)

    @api.model
    def _send_whatsapp(self, order: Any, kind: str) -> Result:
        """Send through the WhatsApp Cloud API, or give a manual click-to-chat link.

        The API needs a Meta business account. Without it, the report carries a
        wa.me link that opens the chat with the text filled in, so a manager can
        send the message by hand.

        :param order: order the message is about
        :param kind: ``maintenance`` or ``ready``
        :return: success flag and a note for the delivery report
        """
        partner = order.partner_id.sudo()
        number = normalize_phone(partner.mobile or partner.phone)
        if not number:
            return False, _("The customer has no phone number.")
        text = self._message_text(order, kind)
        token = self._param("car_service.whatsapp_token")
        phone_number_id = self._param("car_service.whatsapp_phone_number_id")
        if not (token and phone_number_id):
            link = WHATSAPP_LINK.format(number=number, text=quote(text))
            return False, Markup('%s <a href="%s">%s</a>') % (
                escape(_("WhatsApp is not configured. Send it by hand:")),
                link,
                escape(_("open chat")),
            )
        response = post_json(
            WHATSAPP_API.format(phone_number_id=phone_number_id),
            json=self._whatsapp_payload(order, kind, number, text),
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.ok and response.json().get("messages"):
            return True, _("Message sent.")
        return False, _("WhatsApp refused the message: %(error)s", error=response.text)

    @api.model
    def _whatsapp_payload(self, order: Any, kind: str, number: str, text: str) -> dict:
        """Build the Cloud API body: a template message when one is configured.

        Outside the 24-hour customer-service window WhatsApp delivers only approved
        templates, so a template name in the settings is what makes messages arrive.
        A maintenance reminder uses ``car_service.whatsapp_template`` with the vehicle
        and the date as variables; a ready notice uses
        ``car_service.whatsapp_ready_template`` with the vehicle only.

        :param order: order the message is about
        :param kind: ``maintenance`` or ``ready``
        :param number: recipient phone, digits only
        :param text: plain-text message, used when no template is set
        :return: JSON-serializable request body
        """
        ready = kind == KIND_READY
        template = self._param(
            "car_service.whatsapp_ready_template" if ready else "car_service.whatsapp_template"
        )
        base = {"messaging_product": "whatsapp", "to": number}
        if not template:
            return {**base, "type": "text", "text": {"body": text}}
        variables = [self._vehicle_label(order)]
        if not ready:
            variables.append(fields.Date.to_string(order.maintenance_due_date))
        return {
            **base,
            "type": "template",
            "template": {
                "name": template,
                "language": {"code": self._param("car_service.whatsapp_template_lang") or "uk"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": value} for value in variables],
                    }
                ],
            },
        }
