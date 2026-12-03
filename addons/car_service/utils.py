import re

NON_DIGITS = re.compile(r"\D+")
UA_COUNTRY_CODE = "38"


def normalize_phone(value: str | None) -> str:
    """Return a phone number as digits only, in international form without ``+``.

    ``+380 (67) 123-45-67``, ``380671234567`` and the national ``0671234567`` all give
    ``380671234567``, so the same customer is found whichever way the number was typed.

    Args:
        value: phone as the user typed it

    Returns:
        digits of the number, empty if the input has no digits
    """
    digits = NON_DIGITS.sub("", value or "")
    if len(digits) == 10 and digits.startswith("0"):
        return UA_COUNTRY_CODE + digits

    return digits


def normalize_telegram_username(value: str) -> str:
    """Return a Telegram username without spaces and the leading ``@``.

    Args:
        value: username as the user typed it

    Returns:
        bare username, empty if the input held only spaces or ``@``
    """
    return value.strip().lstrip("@").strip()
