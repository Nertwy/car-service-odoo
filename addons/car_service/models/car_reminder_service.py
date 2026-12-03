from odoo import api, models

from ..services import NotificationService


class CarReminderService(models.AbstractModel):
    """Cron entry point for the Telegram chat polling.

    An ``ir.cron`` can only call a model method, so this model exists for that one
    job. Everything else uses ``NotificationService`` directly.
    """

    _name = "car.reminder.service"
    _description = "Customer Notification Delivery"

    @api.model
    def _cron_link_telegram(self) -> None:
        NotificationService(self.env).poll_telegram()
