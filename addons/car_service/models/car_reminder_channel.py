from odoo import fields, models

from ..enums import ReminderChannel


class CarReminderChannel(models.Model):
    _name = "car.reminder.channel"
    _description = "Reminder Channel"
    _order = "sequence, id"

    name = fields.Char(string="Name", required=True, translate=True)
    code = fields.Selection(
        string="Code",
        selection=ReminderChannel.selection(),
        required=True,
        index=True,
    )
    sequence = fields.Integer(string="Sequence", default=10)

    _sql_constraints = [("code_uniq", "unique(code)", "The channel code must be unique.")]
