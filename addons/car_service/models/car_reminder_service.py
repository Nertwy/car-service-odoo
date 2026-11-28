import logging
import os
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import requests
from markupsafe import Markup, escape
from odoo import _, api, fields, models

from ..utils import normalize_phone

_logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
WHATSAPP_API = "https://graph.facebook.com/v21.0/{phone_number_id}/messages"
WHATSAPP_LINK = "https://wa.me/{number}?text={text}"
REQUEST_TIMEOUT = 10
TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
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
    _description = "Maintenance Reminder Delivery"

    @api.model
    def notify(self, order: Any, lead: Any) -> None:
        """Send the maintenance reminder through every channel the customer chose.

        A failing channel never stops the others: its error becomes a line in the
        lead's chatter, so the manager sees what did not reach the customer.

        :param order: delivered service order the reminder is about
        :param lead: CRM lead created for this reminder; receives the delivery report
        """
        partner = order.partner_id.sudo()
        channels = partner.reminder_channel_ids
        if not channels:
            return
        service = self.with_context(lang=order.company_id.partner_id.lang or self.env.lang)
        report = Markup("")
        for channel in channels:
            handler = getattr(service, f"_send_{channel.code}")
            try:
                with self.env.cr.savepoint():
                    ok, note = handler(order)
            except ReminderError as exc:
                _logger.warning(
                    "Reminder channel %s unreachable for order %s: %s",
                    channel.code,
                    order.name,
                    exc,
                )
                ok, note = False, service._unreachable_note(exc)
            except Exception:
                _logger.exception(
                    "Reminder channel %s failed for order %s", channel.code, order.name
                )
                ok, note = False, _("Unexpected error, see the server log.")
            icon = "✅" if ok else "⚠️"
            report += Markup("<li>%s <b>%s</b>: %s</li>") % (icon, channel.name, note)
        lead.message_post(
            body=Markup("<p>%s</p><ul>%s</ul>")
            % (service.env._("Maintenance reminder delivery:"), report),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

    @api.model
    def link_telegram_chats(self, partners: Any) -> int:
        """Bind customers to their Telegram chat with the bot by username.

        A bot can write only to a user who pressed Start in it, and Telegram then
        reports that user's chat id in the bot's updates. Updates are matched to
        partners by username, ignoring case.

        :param partners: partners that have a username but no chat id yet
        :return: number of partners that got a chat id
        """
        token = self._telegram_token()
        wanted = {
            p.telegram_username.lower(): p
            for p in partners.sudo()
            if p.telegram_username and not p.telegram_chat_id
        }
        if not token or not wanted:
            return 0
        response = post_json(
            TELEGRAM_API.format(token=token, method="getUpdates"),
            json={"allowed_updates": ["message"]},
        )
        if not response.ok:
            return 0
        linked = 0
        for update in response.json().get("result", []):
            message = update.get("message") or {}
            username = ((message.get("from") or {}).get("username") or "").lower()
            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            partner = wanted.get(username)
            if (
                partner
                and chat_id
                and chat.get("type") == "private"
                and not partner.telegram_chat_id
            ):
                partner.telegram_chat_id = str(chat_id)
                linked += 1
        return linked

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
    def _reminder_text(self, order: Any) -> str:
        """Compose the plain-text reminder every channel sends.

        :param order: delivered order the reminder is about
        :return: message in the customer's language
        """
        return self._customer_env(order)._(
            "Hello, %(name)s! Your vehicle %(vehicle)s is due for maintenance on %(date)s. "
            "Call us to book a visit.",
            name=order.partner_id.name,
            vehicle=self._vehicle_label(order),
            date=fields.Date.to_string(order.maintenance_due_date),
        )

    @api.model
    def _send_email(self, order: Any) -> Result:
        partner = order.partner_id.sudo()
        if not partner.email:
            return False, _("The customer has no email address.")
        mail = (
            self.env["mail.mail"]
            .sudo()
            .create(
                {
                    "subject": _(
                        "Time for maintenance: %(vehicle)s", vehicle=self._vehicle_label(order)
                    ),
                    "email_from": order.company_id.partner_id.email_formatted or False,
                    "body_html": Markup("<p>%s</p>") % self._reminder_text(order),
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
    def _send_calendar(self, order: Any) -> Result:
        """Invite the customer to an all-day event on the maintenance date.

        Odoo mails the invitation with an ICS file, which phone calendars import,
        so the customer needs an email address even though this is not the email channel.
        Odoo sends no invitation for an event in the past, so a maintenance date that
        has already passed moves the event to tomorrow.

        :param order: delivered order the reminder is about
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
                "description": self._reminder_text(order),
            }
        )
        return True, _("Calendar invitation sent to %(email)s.", email=partner.email)

    @api.model
    def _send_telegram(self, order: Any) -> Result:
        token = self._telegram_token()
        if not token:
            return False, _("The Telegram bot is not configured.")
        partner = order.partner_id.sudo()
        if not partner.telegram_chat_id and not partner.telegram_username:
            return False, _("The customer has no Telegram username.")
        if not partner.telegram_chat_id:
            self.link_telegram_chats(partner)
        if not partner.telegram_chat_id:
            return False, _("The customer has not pressed Start in the bot yet.")
        response = post_json(
            TELEGRAM_API.format(token=token, method="sendMessage"),
            json={"chat_id": partner.telegram_chat_id, "text": self._reminder_text(order)},
        )
        if response.ok and response.json().get("ok"):
            return True, _("Message sent.")
        return False, _("Telegram refused the message: %(error)s", error=response.text)

    @api.model
    def _send_whatsapp(self, order: Any) -> Result:
        """Send through the WhatsApp Cloud API, or give a manual click-to-chat link.

        The API needs a Meta business account. Without it, the report carries a
        wa.me link that opens the chat with the text filled in, so a manager can
        send the reminder by hand.

        :param order: delivered order the reminder is about
        :return: success flag and a note for the delivery report
        """
        partner = order.partner_id.sudo()
        number = normalize_phone(partner.mobile or partner.phone)
        if not number:
            return False, _("The customer has no phone number.")
        text = self._reminder_text(order)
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
            json=self._whatsapp_payload(order, number, text),
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.ok and response.json().get("messages"):
            return True, _("Message sent.")
        return False, _("WhatsApp refused the message: %(error)s", error=response.text)

    @api.model
    def _whatsapp_payload(self, order: Any, number: str, text: str) -> dict:
        """Build the Cloud API body: a template message when one is configured.

        Outside the 24-hour customer-service window WhatsApp delivers only approved
        templates, so a template name in the settings is what makes reminders arrive.

        :param order: delivered order the reminder is about
        :param number: recipient phone, digits only
        :param text: plain-text reminder, used when no template is set
        :return: JSON-serializable request body
        """
        template = self._param("car_service.whatsapp_template")
        base = {"messaging_product": "whatsapp", "to": number}
        if not template:
            return {**base, "type": "text", "text": {"body": text}}
        return {
            **base,
            "type": "template",
            "template": {
                "name": template,
                "language": {"code": self._param("car_service.whatsapp_template_lang") or "uk"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": self._vehicle_label(order)},
                            {
                                "type": "text",
                                "text": fields.Date.to_string(order.maintenance_due_date),
                            },
                        ],
                    }
                ],
            },
        }
