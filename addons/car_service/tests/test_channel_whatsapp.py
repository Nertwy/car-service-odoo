from odoo.tests import tagged

from .common import DAYS_DUE, CarServiceCase


@tagged("post_install", "-at_install")
class TestWhatsAppChannel(CarServiceCase):
    def test_without_configuration_the_report_gives_a_manual_link(self) -> None:
        self.params.set_param("car_service.whatsapp_token", "")
        self._owner_uses("whatsapp")
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertFalse(self.api.calls)
        self.assertIn("https://wa.me/380501112233", self._messages(order.maintenance_lead_id))

    def test_message_goes_through_the_cloud_api(self) -> None:
        self._enable_whatsapp()
        self._owner_uses("whatsapp")
        self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        (call,) = self.api.calls

        self.assertIn("/1234567890/messages", call.url)
        self.assertEqual(call.json["to"], "380501112233")
        self.assertEqual(call.headers["Authorization"], "Bearer WATOKEN")

    def test_template_is_used_when_configured(self) -> None:
        self._enable_whatsapp(whatsapp_template="service_reminder")
        self._owner_uses("whatsapp")
        self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        (payload,) = self.api.whatsapp_messages

        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["template"]["name"], "service_reminder")

    def test_refusal_from_whatsapp_is_reported(self) -> None:
        self._enable_whatsapp()
        self._owner_uses("whatsapp")
        self.api.refuse = True
        order = self._delivered(DAYS_DUE)

        self.Order._cron_create_maintenance_leads()

        self.assertIn("refused", self._messages(order.maintenance_lead_id))
        self.assertTrue(order.reminder_sent)
