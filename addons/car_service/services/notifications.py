import logging
import os
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Any, NamedTuple

from markupsafe import Markup, escape
from odoo import fields
from odoo.exceptions import UserError

from ..enums import NotificationKind, ReminderChannel
from ..exceptions import ReminderError
from ..utils import normalize_phone
from .http import ApiResult
from .telegram import TelegramBot, start_link
from .whatsapp import WhatsAppClient, build_payload, click_to_chat_link

_logger = logging.getLogger(__name__)

TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
ALARM_ONE_DAY = "calendar.alarm_notif_5"


class DeliveryResult(NamedTuple):
    """What one channel did with a notification, as shown in the delivery report."""

    ok: bool
    note: str


class NotificationService:
    """Delivers customer notifications through the channels each customer chose.

    The class holds no state besides the Odoo environment. Records and the environment
    stay ``Any``, as the ORM is dynamic; everything the service itself defines is typed.
    Texts are translated through ``self.env._``, so a copy of the service bound to
    another language (``in_lang``) produces text in that language.
    """

    def __init__(self, env: Any) -> None:
        self.env = env

    def in_lang(self, lang: str) -> "NotificationService":
        """Return a service whose translations use the given language.

        Args:
            lang: language code such as ``uk_UA``

        Returns:
            a service sharing this one's transaction
        """
        return NotificationService(self.env(context={**self.env.context, "lang": lang}))

    def _staff_service(self, order: Any) -> "NotificationService":
        """Return the service in the staff language: the company's, not the cron user's."""
        return self.in_lang(order.company_id.partner_id.lang or self.env.lang)

    def _customer_service(self, order: Any) -> "NotificationService":
        """Return the service in the customer's language, for text the customer reads."""
        partner = order.partner_id

        return self.in_lang(partner.lang or order.company_id.partner_id.lang or self.env.lang)

    def notify(
        self, order: Any, target: Any, kind: NotificationKind = NotificationKind.MAINTENANCE
    ) -> None:
        """Send a notification through every channel the customer chose.

        A failing channel never stops the others: its error becomes a line in the
        report posted on ``target``, so the staff see what did not reach the customer.
        The calendar channel only makes sense for a maintenance date, so a ready
        notice skips it.

        Args:
            order: service order the notification is about
            target: record whose chatter receives the delivery report
            kind: what the customer is told
        """
        channels = order.partner_id.sudo().reminder_channel_ids
        if kind == NotificationKind.READY:
            channels = channels.filtered(lambda c: c.code != ReminderChannel.CALENDAR.value)
        if not channels:
            return

        staff = self._staff_service(order)
        senders: dict[str, Callable[[Any, NotificationKind], DeliveryResult]] = {
            ReminderChannel.EMAIL.value: staff.send_email,
            ReminderChannel.CALENDAR.value: staff.send_calendar,
            ReminderChannel.TELEGRAM.value: staff.send_telegram,
            ReminderChannel.WHATSAPP.value: staff.send_whatsapp,
        }

        report = Markup("")
        for channel in channels:
            result = staff._run_channel(senders[channel.code], channel.code, order, kind)
            icon = "✅" if result.ok else "⚠️"
            report += Markup("<li>%s <b>%s</b>: %s</li>") % (icon, channel.name, result.note)

        heading = (
            staff.env._("Vehicle ready notification delivery:")
            if kind == NotificationKind.READY
            else staff.env._("Maintenance reminder delivery:")
        )

        target.message_post(
            body=Markup("<p>%s</p><ul>%s</ul>") % (heading, report),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

    def _run_channel(
        self,
        sender: Callable[[Any, NotificationKind], DeliveryResult],
        code: str,
        order: Any,
        kind: NotificationKind,
    ) -> DeliveryResult:
        """Run one channel in a savepoint and turn any failure into a report line.

        Args:
            sender: the channel's send method
            code: channel code, for the log
            order: order the notification is about
            kind: what the customer is told

        Returns:
            the channel's result, or a failed result describing the error
        """
        try:
            with self.env.cr.savepoint():
                return sender(order, kind)
        except ReminderError as exc:
            _logger.warning("Channel %s unreachable for order %s: %s", code, order.name, exc)
            return DeliveryResult(False, self.unreachable_note(exc))
        except Exception:
            _logger.exception("Channel %s failed for order %s", code, order.name)
            return DeliveryResult(False, self.env._("Unexpected error, see the server log."))

    def unreachable_note(self, error: ReminderError) -> str:
        """Describe a network failure for the delivery report.

        Args:
            error: failure raised by the API clients

        Returns:
            translated note naming only the kind of error
        """
        return str(self.env._("The service is unreachable (%(kind)s).", kind=str(error)))

    def param(self, key: str) -> str:
        """Read a system parameter.

        Args:
            key: parameter name

        Returns:
            its value, empty if it is not set
        """
        return str(self.env["ir.config_parameter"].sudo().get_param(key, "") or "")

    def telegram_token(self) -> str:
        """Return the Telegram bot token, kept out of the repository.

        The ``car_service.telegram_bot_token`` system parameter wins when set, so a
        token can be changed from the interface; otherwise the ``TELEGRAM_BOT_TOKEN``
        variable from the ignored ``.env`` file is used.

        Returns:
            the token, empty if neither source has one
        """
        return self.param("car_service.telegram_bot_token") or os.environ.get(
            TELEGRAM_TOKEN_ENV, ""
        )

    def vehicle_label(self, order: Any) -> str:
        """Name the vehicle the way a customer recognises it, plate included."""
        vehicle = order.vehicle_id
        name = " ".join(filter(None, [vehicle.brand_id.name, vehicle.model]))

        return f"{name} ({vehicle.license_plate})" if name else str(vehicle.license_plate)

    def message_text(self, order: Any, kind: NotificationKind) -> str:
        """Compose the plain-text message every channel sends.

        Args:
            order: order the message is about
            kind: what the customer is told

        Returns:
            message in the customer's language
        """
        env = self._customer_service(order).env
        name = order.partner_id.name
        vehicle = self.vehicle_label(order)

        if kind == NotificationKind.READY:
            return str(
                env._(
                    "Hello, %(name)s! Your vehicle %(vehicle)s is ready. You can pick it up.",
                    name=name,
                    vehicle=vehicle,
                )
            )

        return str(
            env._(
                "Hello, %(name)s! Your vehicle %(vehicle)s is due for maintenance on %(date)s. "
                "Call us to book a visit.",
                name=name,
                vehicle=vehicle,
                date=fields.Date.to_string(order.maintenance_due_date),
            )
        )

    def message_subject(self, order: Any, kind: NotificationKind) -> str:
        """Compose the email subject in the customer's language.

        Args:
            order: order the message is about
            kind: what the customer is told

        Returns:
            subject line
        """
        env = self._customer_service(order).env
        vehicle = self.vehicle_label(order)

        if kind == NotificationKind.READY:
            return str(env._("Your vehicle is ready: %(vehicle)s", vehicle=vehicle))

        return str(env._("Time for maintenance: %(vehicle)s", vehicle=vehicle))

    def send_email(self, order: Any, kind: NotificationKind) -> DeliveryResult:
        """Email the message to the customer.

        Args:
            order: order the message is about
            kind: what the customer is told

        Returns:
            the delivery result
        """
        partner = order.partner_id.sudo()
        if not partner.email:
            return DeliveryResult(False, self.env._("The customer has no email address."))

        mail = (
            self.env["mail.mail"]
            .sudo()
            .create(
                {
                    "subject": self.message_subject(order, kind),
                    "email_from": order.company_id.partner_id.email_formatted or False,
                    "body_html": Markup("<p>%s</p>") % self.message_text(order, kind),
                    "email_to": partner.email,
                }
            )
        )
        mail.send(raise_exception=False)

        if mail.state == "sent":
            return DeliveryResult(True, self.env._("Email sent to %(email)s.", email=partner.email))

        if mail.state == "exception":
            return DeliveryResult(
                False,
                self.env._(
                    "Email could not be sent: %(reason)s", reason=mail.failure_reason or "?"
                ),
            )

        return DeliveryResult(True, self.env._("Email queued for %(email)s.", email=partner.email))

    def send_calendar(self, order: Any, kind: NotificationKind) -> DeliveryResult:
        """Invite the customer to an all-day event on the maintenance date.

        Odoo mails the invitation with an ICS file, which phone calendars import,
        so the customer needs an email address even though this is not the email channel.
        Odoo sends no invitation for an event in the past, so a maintenance date that
        has already passed moves the event to tomorrow.

        Args:
            order: delivered order the reminder is about
            kind: what the customer is told

        Returns:
            the delivery result
        """
        partner = order.partner_id.sudo()
        if not partner.email:
            return DeliveryResult(
                False,
                self.env._(
                    "The customer has no email address, so no calendar invitation can be sent."
                ),
            )

        tomorrow = fields.Date.context_today(self.env["res.partner"]) + timedelta(days=1)
        due = max(order.maintenance_due_date, tomorrow)
        name = self._customer_service(order).env._(
            "Maintenance: %(vehicle)s", vehicle=self.vehicle_label(order)
        )

        self.env["calendar.event"].sudo().create(
            {
                "name": name,
                "allday": True,
                "start_date": due,
                "stop_date": due,
                "partner_ids": [(4, partner.id)],
                "alarm_ids": [(4, self.env.ref(ALARM_ONE_DAY).id)],
                "description": self.message_text(order, kind),
            }
        )

        return DeliveryResult(
            True, self.env._("Calendar invitation sent to %(email)s.", email=partner.email)
        )

    def send_telegram(self, order: Any, kind: NotificationKind) -> DeliveryResult:
        """Message the customer through the bot, linking their chat first if needed.

        Args:
            order: order the message is about
            kind: what the customer is told

        Returns:
            the delivery result
        """
        token = self.telegram_token()
        if not token:
            return DeliveryResult(False, self.env._("The Telegram bot is not configured."))

        partner = order.partner_id.sudo()
        has_way_to_link = partner.telegram_username or partner.telegram_link_code
        if not partner.telegram_chat_id and not has_way_to_link:
            return DeliveryResult(False, self.env._("The customer has not connected Telegram."))

        if not partner.telegram_chat_id:
            self.link_telegram_chats(partner)
        if not partner.telegram_chat_id:
            return DeliveryResult(
                False, self.env._("The customer has not pressed Start in the bot yet.")
            )

        sent = TelegramBot(token).send(partner.telegram_chat_id, self.message_text(order, kind))

        return self._sent_result(sent, "Telegram")

    def send_whatsapp(self, order: Any, kind: NotificationKind) -> DeliveryResult:
        """Send through the WhatsApp Cloud API, or give a manual click-to-chat link.

        The API needs a Meta business account. Without it, the report carries a
        wa.me link that opens the chat with the text filled in, so a manager can
        send the message by hand. A maintenance reminder uses the
        ``car_service.whatsapp_template`` template with the vehicle and the date as
        variables; a ready notice uses ``car_service.whatsapp_ready_template`` with
        the vehicle only.

        Args:
            order: order the message is about
            kind: what the customer is told

        Returns:
            the delivery result
        """
        partner = order.partner_id.sudo()
        number = normalize_phone(partner.mobile or partner.phone)
        if not number:
            return DeliveryResult(False, self.env._("The customer has no phone number."))

        text = self.message_text(order, kind)
        token = self.param("car_service.whatsapp_token")
        phone_number_id = self.param("car_service.whatsapp_phone_number_id")

        if not (token and phone_number_id):
            note = Markup('%s <a href="%s">%s</a>') % (
                escape(self.env._("WhatsApp is not configured. Send it by hand:")),
                click_to_chat_link(number, text),
                escape(self.env._("open chat")),
            )
            return DeliveryResult(False, note)

        ready = kind == NotificationKind.READY
        variables = [self.vehicle_label(order)]
        if not ready:
            variables.append(fields.Date.to_string(order.maintenance_due_date))

        payload = build_payload(
            number,
            text,
            template=self.param(
                "car_service.whatsapp_ready_template" if ready else "car_service.whatsapp_template"
            ),
            language=self.param("car_service.whatsapp_template_lang"),
            variables=variables,
        )

        sent = WhatsAppClient(token, phone_number_id).send(payload)

        return self._sent_result(sent, "WhatsApp")

    def _sent_result(self, sent: ApiResult, service: str) -> DeliveryResult:
        """Turn the answer of a messaging API into a delivery result.

        Args:
            sent: answer of the API client
            service: name of the service, for the refusal note

        Returns:
            success, or a failure carrying the service's own error text
        """
        if sent.ok:
            return DeliveryResult(True, self.env._("Message sent."))

        return DeliveryResult(
            False,
            self.env._(
                "%(service)s refused the message: %(error)s", service=service, error=sent.error
            ),
        )

    def link_telegram_chats(self, partners: Any = None) -> int:
        """Bind customers to their Telegram chat with the bot.

        A bot can write only to a user who pressed Start in it, and Telegram then
        reports that user's chat id in the bot's updates. A ``/start <code>`` message
        matches the partner whose personal link carried that code; otherwise the
        sender's username is matched to the partner's, ignoring case.

        Args:
            partners: partners to look for; by default every partner still waiting for a link
                code or a chat

        Returns:
            number of partners that got a chat id

        Raises:
            ReminderError: Telegram could not be reached
        """
        token = self.telegram_token()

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
        bot = TelegramBot(token)

        linked = 0
        for message in bot.private_messages():
            partner = by_code.get(message.start_code) or by_name.get(message.username)
            if partner and not partner.telegram_chat_id:
                self._link_telegram_chat(bot, partner, message.chat_id)
                linked += 1

        return linked

    def _link_telegram_chat(self, bot: TelegramBot, partner: Any, chat_id: str) -> None:
        """Store the chat, drop the one-time link and greet the customer.

        Args:
            bot: client for the bot the customer opened
            partner: partner who opened the bot
            chat_id: id of the private chat
        """
        partner.write(
            {"telegram_chat_id": chat_id, "telegram_link_code": False, "telegram_link": False}
        )

        lang = partner.lang or self.env.company.partner_id.lang or self.env.lang
        greeting = self.in_lang(lang).env._(
            "Telegram is connected. We will message you here about your vehicle."
        )

        try:
            bot.send(chat_id, greeting)
        except ReminderError as exc:
            _logger.warning("Telegram greeting for partner %s failed: %s", partner.id, exc)

    def poll_telegram(self) -> None:
        """Poll the bot so customers who tapped their link get bound within a minute."""
        try:
            self.link_telegram_chats()
        except ReminderError as exc:
            _logger.warning("Telegram link polling failed: %s", exc)

    def create_telegram_link(self, partner: Any) -> str:
        """Give the partner a one-time ``t.me`` link that connects their chat.

        The link carries a random code. When the customer taps it and presses Start,
        the bot receives ``/start <code>`` and ``link_telegram_chats`` binds the chat,
        so no username has to be typed in.

        Args:
            partner: customer to connect

        Returns:
            the link to hand to the customer

        Raises:
            UserError: the bot is not configured or Telegram cannot be reached
        """
        token = self.telegram_token()
        if not token:
            raise UserError(self.env._("The Telegram bot is not configured."))

        try:
            bot_username = TelegramBot(token).username()
        except ReminderError as exc:
            raise UserError(self.unreachable_note(exc)) from None
        if not bot_username:
            raise UserError(
                self.env._("Telegram did not return the bot name. Check the bot token.")
            )

        code = secrets.token_urlsafe(8)
        link = start_link(bot_username, code)
        partner.sudo().write({"telegram_link_code": code, "telegram_link": link})

        return link
