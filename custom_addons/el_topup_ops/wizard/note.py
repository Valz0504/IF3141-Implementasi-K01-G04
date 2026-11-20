from odoo import _, fields, models
from odoo.exceptions import ValidationError


class ElTopupNoteWizard(models.TransientModel):
    _name = "el.topup.note.wizard"
    _description = "Catatan Tindakan El Topup"

    operation = fields.Selection(
        [("escalate", "Eskalasi"), ("guide", "Arahan"), ("approve", "Setujui"), ("reject", "Tolak"), ("substitute", "Aktifkan Pengganti")],
        required=True, readonly=True,
    )
    ticket_id = fields.Many2one("el.topup.ticket", string="Tiket", readonly=True)
    request_id = fields.Many2one("el.topup.request", string="Pengajuan", readonly=True)
    note = fields.Text("Catatan", required=True)

    def action_confirm(self):
        self.ensure_one()
        note = (self.note or "").strip()
        if not note:
            raise ValidationError(_("Isi catatan sebelum mengonfirmasi."))
        if self.operation == "escalate":
            self.ticket_id._escalate(note)
        elif self.operation == "guide":
            self.ticket_id._guide(note)
        elif self.operation == "substitute":
            self.request_id._activate_substitute(note)
        else:
            self.request_id._decide(self.operation, note)
        return {"type": "ir.actions.act_window_close"}
