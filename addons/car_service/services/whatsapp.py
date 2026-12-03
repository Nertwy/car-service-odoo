from typing import Any
from urllib.parse import quote

from .http import ApiResult, post_json

API_URL = "https://graph.facebook.com/v21.0/{phone_number_id}/messages"
CLICK_TO_CHAT = "https://wa.me/{number}?text={text}"
DEFAULT_TEMPLATE_LANGUAGE = "uk"


def click_to_chat_link(number: str, text: str) -> str:
    """Build a link that opens a WhatsApp chat with the text already typed in.

    Args:
        number: recipient phone, digits only
        text: message to prefill

    Returns:
        the ``wa.me`` link
    """
    return CLICK_TO_CHAT.format(number=number, text=quote(text))


def build_payload(
    number: str,
    text: str,
    template: str = "",
    language: str = "",
    variables: list[str] | None = None,
) -> dict[str, Any]:
    """Build the Cloud API body: a template message when a template is named.

    Outside the 24-hour customer-service window WhatsApp delivers only approved
    templates, so naming one is what makes messages arrive.

    Args:
        number: recipient phone, digits only
        text: plain-text message, used when no template is given
        template: name of an approved template
        language: template language code
        variables: values for the template's body variables, in order

    Returns:
        JSON-serializable request body
    """
    base: dict[str, Any] = {"messaging_product": "whatsapp", "to": number}
    if not template:
        return {**base, "type": "text", "text": {"body": text}}

    return {
        **base,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": language or DEFAULT_TEMPLATE_LANGUAGE},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": value} for value in variables or []],
                }
            ],
        },
    }


class WhatsAppClient:
    """Thin client for sending messages through the WhatsApp Cloud API."""

    def __init__(self, token: str, phone_number_id: str) -> None:
        self._token = token
        self._phone_number_id = phone_number_id

    def send(self, payload: dict[str, Any]) -> ApiResult:
        """Post a prepared message body.

        Args:
            payload: body from ``build_payload``

        Returns:
            whether WhatsApp accepted it, and its answer when it did not

        Raises:
            ReminderError: WhatsApp could not be reached
        """
        response = post_json(
            API_URL.format(phone_number_id=self._phone_number_id),
            json=payload,
            headers={"Authorization": f"Bearer {self._token}"},
        )
        if response.ok and response.json().get("messages"):
            return ApiResult(True, "")

        return ApiResult(False, response.text)
