from odoo import api, fields, models


class ElTopupDeliveryWizard(models.TransientModel):
    _name = "el.topup.delivery.wizard"
    _description = "Atur Jadwal Penyerahan"

    order_id = fields.Many2one("el.topup.order", string="Pesanan", required=True, readonly=True)
    rescheduling = fields.Boolean(compute="_compute_rescheduling")
    meeting_at = fields.Datetime("Waktu pertemuan", required=True)
    coordination = fields.Text("Catatan koordinasi", required=True)
    change_reason = fields.Text("Alasan perubahan")

    @api.depends("order_id", "order_id.schedule_ids")
    def _compute_rescheduling(self):
        for wizard in self:
            wizard.rescheduling = bool(wizard.order_id.schedule_ids)

    def action_save(self):
        self.ensure_one()
        self.env["el.topup.delivery.schedule"].create({
            "order_id": self.order_id.id,
            "meeting_at": self.meeting_at,
            "coordination": self.coordination,
            "change_reason": self.change_reason,
        })
        return {"type": "ir.actions.act_window_close"}
