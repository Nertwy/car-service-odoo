class ReminderError(Exception):
    """An external messaging service could not be reached.

    The message is only the class name of the network error, so it is safe to show to
    CRM users: the original text can contain the bot token.
    """
