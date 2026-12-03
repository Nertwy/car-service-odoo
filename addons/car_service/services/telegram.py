from dataclasses import dataclass

from .http import ApiResult, post_json

API_URL = "https://api.telegram.org/bot{token}/{method}"
START_LINK = "https://t.me/{bot}?start={code}"
START_COMMAND = "/start "


@dataclass(frozen=True)
class IncomingMessage:
    """A message a user wrote to the bot in a private chat."""

    chat_id: str
    username: str
    text: str

    @property
    def start_code(self) -> str:
        """Return the payload of a ``/start <code>`` message, empty for any other text."""
        text = self.text.strip()

        return text.removeprefix(START_COMMAND).strip() if text.startswith(START_COMMAND) else ""


def start_link(bot_username: str, code: str) -> str:
    """Build the link that opens the bot and passes the code to ``/start``.

    Args:
        bot_username: username of the bot, without ``@``
        code: one-time code Telegram echoes back in ``/start <code>``

    Returns:
        the ``t.me`` link to give to a customer
    """
    return START_LINK.format(bot=bot_username, code=code)


class TelegramBot:
    """Thin client for the parts of the Telegram Bot API the module uses."""

    def __init__(self, token: str) -> None:
        self._token = token

    def _url(self, method: str) -> str:
        return API_URL.format(token=self._token, method=method)

    def username(self) -> str | None:
        """Return the bot's own username, or None when Telegram rejects the token.

        Raises:
            ReminderError: Telegram could not be reached
        """
        response = post_json(self._url("getMe"))
        if not response.ok:
            return None

        username = (response.json().get("result") or {}).get("username")

        return str(username) if username else None

    def private_messages(self) -> list[IncomingMessage]:
        """Return the waiting messages written in private chats.

        Telegram keeps updates for 24 hours and hands them out until they are
        acknowledged; the module never acknowledges, so every call sees them all.
        Messages from groups are dropped, so reminders can never end up in a group.

        Returns:
            private messages, oldest first

        Raises:
            ReminderError: Telegram could not be reached
        """
        response = post_json(self._url("getUpdates"), json={"allowed_updates": ["message"]})
        if not response.ok:
            return []

        messages: list[IncomingMessage] = []
        for update in response.json().get("result", []):
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            if chat.get("type") != "private" or not chat.get("id"):
                continue
            username = (message.get("from") or {}).get("username") or ""

            messages.append(
                IncomingMessage(
                    chat_id=str(chat["id"]),
                    username=str(username).lower(),
                    text=str(message.get("text") or ""),
                )
            )

        return messages

    def send(self, chat_id: str, text: str) -> ApiResult:
        """Send a text message to a chat.

        Args:
            chat_id: id of a chat that already started the bot
            text: message text

        Returns:
            whether Telegram accepted it, and its answer when it did not

        Raises:
            ReminderError: Telegram could not be reached
        """
        response = post_json(self._url("sendMessage"), json={"chat_id": chat_id, "text": text})
        if response.ok and response.json().get("ok"):
            return ApiResult(True, "")

        return ApiResult(False, response.text)
