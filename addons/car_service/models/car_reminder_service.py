from typing import Any

from odoo import api, models

from ..enums import NotificationKind
from ..exceptions import ReminderError
from ..services import NotificationService


class CarReminderService(models.AbstractModel):
    """Odoo entry point for ``NotificationService``.

    The logic lives in ``services``; this model exists so that crons, other models and
    tests can reach it through ``env["car.reminder.service"]``.
    """

    _name = "car.reminder.service"
    _description = "Customer Notification Delivery"

    def _service(self) -> NotificationService:
        return NotificationService(self.env)

    @api.model
    def notify(
        self, order: Any, target: Any, kind: NotificationKind = NotificationKind.MAINTENANCE
    ) -> None:
        self._service().notify(order, target, kind)

    @api.model
    def link_telegram_chats(self, partners: Any = None) -> int:
        return self._service().link_telegram_chats(partners)

    @api.model
    def create_telegram_link(self, partner: Any) -> str:
        return self._service().create_telegram_link(partner)

    @api.model
    def unreachable_note(self, error: ReminderError) -> str:
        return self._service().unreachable_note(error)

    @api.model
    def _cron_link_telegram(self) -> None:
        self._service().poll_telegram()
