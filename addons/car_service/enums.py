from enum import StrEnum


class SelectionEnum(StrEnum):
    """Base for enums that expose Odoo selection values and English labels."""

    @classmethod
    def selection(cls) -> list[tuple[str, str]]:
        return [(member.value, member.name.replace("_", " ").title()) for member in cls]


class ServiceOrderState(SelectionEnum):
    """Lifecycle stages of a service order."""

    RECEIVED = "new"
    DIAGNOSTICS = "diagnostics"
    REPAIR = "repair"
    DONE = "done"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class ServiceOrderLineType(SelectionEnum):
    """Kinds of lines in a service order."""

    WORK = "work"
    PART = "part"


class ReminderChannel(SelectionEnum):
    """Ways a customer can receive a maintenance reminder."""

    EMAIL = "email"
    TELEGRAM = "telegram"
    WHATSAPP = "whatsapp"
    CALENDAR = "calendar"


class NotificationKind(StrEnum):
    """What a customer notification is about."""

    MAINTENANCE = "maintenance"
    READY = "ready"
