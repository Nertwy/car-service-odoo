import os
from datetime import timedelta
from typing import Any, NamedTuple
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

POST = "odoo.addons.car_service.services.http.requests.post"
TELEGRAM_HOST = "api.telegram.org"

DAYS_DUE = 200
DAYS_DUE_SOON = 172
DAYS_NOT_DUE = 30
DAYS_EXPIRED = 400


class FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, payload: dict, ok: bool = True) -> None:
        self.payload = payload
        self.ok = ok
        self.status_code = 200 if ok else 400
        self.text = str(payload)

    def json(self) -> dict:
        return self.payload


class ApiCall(NamedTuple):
    """One request the module sent to an external messaging API."""

    url: str
    json: dict
    headers: dict


class FakeMessagingApi:
    """Replaces ``requests.post`` for both Telegram and WhatsApp and records every call.

    Tests describe the world (``add_update``, ``refuse``, ``error``) and then assert on
    what was sent, so they do not depend on how many HTTP calls the service makes or in
    which order.

    Attributes:
        calls: every request, in the order it was made
        updates: raw updates that Telegram's ``getUpdates`` returns
        bot_username: name Telegram's ``getMe`` returns
        refuse: when True the API answers every call with an error
        error: exception raised by every call, to simulate a network failure
    """

    def __init__(self) -> None:
        self.calls: list[ApiCall] = []
        self.updates: list[dict] = []
        self.bot_username = "my_service_bot"
        self.refuse = False
        self.error: Exception | None = None

    def __call__(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append(ApiCall(url, kwargs.get("json") or {}, kwargs.get("headers") or {}))

        if self.error:
            raise self.error
        if self.refuse:
            return FakeResponse({"ok": False}, ok=False)
        if TELEGRAM_HOST in url:
            return self._telegram(url.rsplit("/", 1)[-1])

        return FakeResponse({"messages": [{"id": "wamid"}]})

    def _telegram(self, method: str) -> FakeResponse:
        if method == "getUpdates":
            return FakeResponse({"ok": True, "result": self.updates})
        if method == "getMe":
            return FakeResponse({"ok": True, "result": {"username": self.bot_username}})

        return FakeResponse({"ok": True})

    def add_update(self, username: str, chat_id: int, chat_type: str = "private", text: str = "") -> None:
        """Queue a message the bot will find in ``getUpdates``.

        Args:
            username: Telegram username of the sender
            chat_id: id of the chat the message came from
            chat_type: ``private``, ``group`` or ``supergroup``
            text: message text
        """
        message = {"from": {"username": username}, "chat": {"id": chat_id, "type": chat_type}, "text": text}
        self.updates.append({"message": message})

    @property
    def telegram_messages(self) -> list[dict]:
        """Bodies of the messages sent to customers through the Telegram bot."""
        return [c.json for c in self.calls if TELEGRAM_HOST in c.url and c.url.endswith("/sendMessage")]

    @property
    def whatsapp_messages(self) -> list[dict]:
        """Bodies of the messages sent through the WhatsApp Cloud API."""
        return [c.json for c in self.calls if TELEGRAM_HOST not in c.url]

    def telegram_texts(self, chat_id: str) -> list[str]:
        """Return the texts the bot sent to one chat.

        Args:
            chat_id: id of the chat

        Returns:
            texts in the order they were sent
        """
        return [m["text"] for m in self.telegram_messages if m["chat_id"] == chat_id]


@tagged("post_install", "-at_install")
class CarServiceCase(TransactionCase):
    """Base for tests that need a customer, a vehicle, a mechanic and a fake messaging API.

    Every test gets a fresh ``self.api`` already patched in, and an environment
    without ``TELEGRAM_BOT_TOKEN``, so nothing depends on the developer's machine.
    """

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.Order = cls.env["car.service.order"]
        cls.owner = cls.env["res.partner"].create(
            {"name": "Test Owner", "email": "owner@example.com", "mobile": "+380 (50) 111-22-33"}
        )
        cls.vehicle = cls.env["car.vehicle"].create({"license_plate": "KA 2222 AA", "owner_id": cls.owner.id})
        cls.mechanic = cls.env["res.users"].create({"name": "Test Mechanic", "login": "test_mechanic"})
        cls.env.company.partner_id.lang = "en_US"
        cls.today = fields.Date.context_today(cls.Order)

    def setUp(self) -> None:
        super().setUp()
        self.api = FakeMessagingApi()
        self._start_patch(patch(POST, new=self.api))
        self._start_patch(patch.dict(os.environ))
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)

    def _start_patch(self, patcher: Any) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    def _channel(self, code: str) -> Any:
        return self.env.ref(f"car_service.reminder_channel_{code}")

    def _owner_uses(self, *codes: str, **vals: Any) -> None:
        channels = self.env["car.reminder.channel"].browse([self._channel(code).id for code in codes])
        self.owner.write({"reminder_channel_ids": channels, **vals})

    def _enable_telegram(self, token: str = "TESTTOKEN") -> None:
        self.params.set_param("car_service.telegram_bot_token", token)

    def _enable_whatsapp(self, **templates: str) -> None:
        self.params.set_param("car_service.whatsapp_token", "WATOKEN")
        self.params.set_param("car_service.whatsapp_phone_number_id", "1234567890")
        for key, value in templates.items():
            self.params.set_param(f"car_service.{key}", value)

    def _other_customer(self, name: str, plate: str, **vals: Any) -> tuple[Any, Any]:
        partner = self.env["res.partner"].create({"name": name, **vals})
        vehicle = self.env["car.vehicle"].create({"license_plate": plate, "owner_id": partner.id})

        return partner, vehicle

    def _done_order(self, vehicle: Any = None) -> Any:
        order = self.Order.create(
            {
                "vehicle_id": (vehicle or self.vehicle).id,
                "mechanic_id": self.mechanic.id,
                "line_ids": [(0, 0, {"name": "Oil change", "price_unit": 300.0})],
            }
        )

        order.action_start_diagnostics()
        order.action_start_repair()
        order.action_mark_done()

        return order

    def _delivered(self, delivered_days_ago: int, vehicle: Any = None) -> Any:
        order = self._done_order(vehicle)

        order.action_deliver()
        order.date_delivered = self.today - timedelta(days=delivered_days_ago)

        return order

    def _messages(self, record: Any) -> str:
        return " ".join(record.message_ids.mapped("body") or [])

    def _mails_to(self, email: str) -> Any:
        return self.env["mail.mail"].search([("email_to", "=", email)])

    def _events_of(self, partner: Any) -> Any:
        return self.env["calendar.event"].search([("partner_ids", "in", partner.id)])
