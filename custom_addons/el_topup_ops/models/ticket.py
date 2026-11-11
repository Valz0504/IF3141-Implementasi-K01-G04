from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


TICKET_STATES = [
    ("new", "Baru"),
    ("handling", "Ditangani"),
    ("manager", "Menunggu Arahan Manajer"),
    ("owner", "Menunggu Arahan Owner"),
    ("closed", "Selesai"),
]
TICKET_PRIORITIES = [
    ("0", "Rendah"), ("1", "Sedang"), ("2", "Tinggi"), ("3", "Mendesak"),
]
GUIDANCE_GROUPS = {"manager": "el_topup_ops.group_manager", "owner": "el_topup_ops.group_owner"}


class ElTopupTicket(models.Model):
    _name = "el.topup.ticket"
    _description = "Tiket Keluhan Itemku"
    _inherit = ["mail.thread"]
    _order = "last_followup_at desc, id desc"

    name = fields.Char("Judul keluhan", required=True, tracking=True)
    order_id = fields.Many2one("el.topup.order", string="Pesanan Itemku", required=True, ondelete="restrict")
    category = fields.Selection(
        [("general", "Umum"), ("special", "Khusus"), ("urgent", "Mendesak dan serius")],
        string="Kategori keluhan", required=True, tracking=True,
    )
    priority = fields.Selection(TICKET_PRIORITIES, string="Prioritas", required=True, default="1", tracking=True)
    assignee_id = fields.Many2one(
        "res.users", string="Penanggung jawab", required=True, tracking=True, ondelete="restrict",
        domain=lambda self: [("groups_id", "in", [self.env.ref("el_topup_ops.group_cs").id])],
        default=lambda self: self.env.user if self.env.user.has_group("el_topup_ops.group_cs") else False,
    )
    state = fields.Selection(
        TICKET_STATES, string="Status tiket", required=True, readonly=True, tracking=True, default="new",
    )
    description = fields.Text("Uraian keluhan", required=True)
    progress = fields.Text("Tindak lanjut terbaru", tracking=True)
    outcome = fields.Text("Hasil penanganan", tracking=True)
    escalation_note = fields.Text("Permintaan arahan terakhir", readonly=True, copy=False)
    guidance = fields.Text("Arahan terakhir", readonly=True, copy=False)
    guidance_by = fields.Many2one("res.users", string="Pemberi arahan", readonly=True, copy=False)
    closed_at = fields.Datetime("Waktu selesai", readonly=True, copy=False)
    last_followup_at = fields.Datetime("Tindak lanjut terakhir", required=True, readonly=True, copy=False)
    can_guide = fields.Boolean(compute="_compute_permissions")
    can_handle = fields.Boolean(compute="_compute_permissions")

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_permissions(self):
        for ticket in self:
            group = GUIDANCE_GROUPS.get(ticket.state)
            ticket.can_guide = bool(group and self.env.user.has_group(group))
            ticket.can_handle = (
                ticket.state != "closed" and self.env.user.has_group("el_topup_ops.group_cs")
            )

    @api.constrains("assignee_id")
    def _check_assignee(self):
        eligible = self.env.ref("el_topup_ops.group_cs").sudo().users
        for ticket in self:
            if ticket.assignee_id not in eligible:
                raise ValidationError(_("Penanggung jawab tiket harus berperan sebagai Admin Customer Service."))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_cs()
        for vals in vals_list:
            vals.update(
                state="new", last_followup_at=fields.Datetime.now(), escalation_note=False,
                guidance=False, guidance_by=False, closed_at=False,
            )
        return super().create(vals_list)

    def write(self, vals):
        if {"state", "escalation_note", "guidance", "guidance_by", "closed_at", "last_followup_at"}.intersection(vals):
            raise UserError(_("Gunakan tindakan di formulir untuk memperbarui alur tiket."))
        if {"name", "order_id", "category", "priority", "assignee_id", "description", "progress", "outcome"}.intersection(vals):
            self._check_cs()
            if any(ticket.state == "closed" for ticket in self):
                raise UserError(_("Tiket selesai hanya dapat dilihat."))
            if {"category", "order_id"}.intersection(vals) and any(ticket.escalation_note for ticket in self):
                raise UserError(_("Kategori dan pesanan rujukan terkunci setelah eskalasi."))
            vals = dict(vals, last_followup_at=fields.Datetime.now())
        return super().write(vals)

    def _check_cs(self):
        if not self.env.user.has_group("el_topup_ops.group_cs"):
            raise AccessError(_("Tindakan ini hanya tersedia bagi Admin Customer Service."))

    def _check_ticket_write(self):
        self.ensure_one()
        self.check_access_rights("write")
        self.check_access_rule("write")

    def action_start(self):
        self._check_ticket_write()
        self._check_cs()
        if self.state != "new":
            raise UserError(_("Hanya tiket baru yang dapat mulai ditangani."))
        self._update_ticket(state="handling")
        return True

    def action_close(self):
        self._check_ticket_write()
        self._check_cs()
        if self.state != "handling" or not (self.outcome or "").strip():
            raise UserError(_("Isi hasil penanganan dan selesaikan eskalasi sebelum menutup tiket."))
        self._update_ticket(state="closed", closed_at=fields.Datetime.now())
        return True

    def action_escalate(self):
        self._check_escalation()
        return self._note_action("escalate", _("Eskalasi Keluhan"))

    def action_guide(self):
        self._check_guidance()
        return self._note_action("guide", _("Berikan Arahan"))

    def _check_escalation(self):
        self._check_ticket_write()
        self._check_cs()
        if self.state != "handling" or self.category not in ("special", "urgent"):
            raise UserError(_("Eskalasi hanya untuk keluhan khusus atau mendesak yang sedang ditangani."))

    def _check_guidance(self):
        self._check_ticket_write()
        if not self.can_guide:
            raise AccessError(_("Arahan hanya dapat dicatat oleh peran yang dituju."))

    def _note_action(self, operation, title):
        return {
            "type": "ir.actions.act_window", "name": title,
            "res_model": "el.topup.note.wizard", "view_mode": "form", "target": "new",
            "context": {"default_ticket_id": self.id, "default_operation": operation},
        }

    def _escalate(self, note):
        self._check_escalation()
        state = "manager" if self.category == "special" else "owner"
        self._update_ticket(state=state, escalation_note=note, guidance=False, guidance_by=False)
        self.message_post(body=_("Permintaan arahan: %s", note))

    def _guide(self, note):
        self._check_guidance()
        self.flush_recordset(["state"])
        self.message_post(body=_("Arahan penanganan: %s", note))
        self._update_ticket(state="handling", guidance=note, guidance_by=self.env.uid)

    def _update_ticket(self, **vals):
        return super().write(dict(vals, last_followup_at=fields.Datetime.now()))
