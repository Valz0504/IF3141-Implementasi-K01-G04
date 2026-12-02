from datetime import timedelta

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
    description = fields.Text("Uraian keluhan", required=True, tracking=True)
    progress = fields.Text("Tindak lanjut terbaru", tracking=True)
    outcome = fields.Text("Hasil penanganan", tracking=True)
    escalation_note = fields.Text("Permintaan arahan terakhir", readonly=True, copy=False)
    guidance = fields.Text("Arahan terakhir", readonly=True, copy=False)
    guidance_by = fields.Many2one("res.users", string="Pemberi arahan", readonly=True, copy=False)
    escalation_request_id = fields.Many2one(
        "el.topup.request", string="Pengajuan eskalasi", readonly=True, ondelete="restrict", copy=False,
    )
    escalation_ids = fields.One2many("el.topup.request", "source_ticket_id", string="Riwayat eskalasi")
    received_at = fields.Datetime("Keluhan diterima pada", tracking=True)
    first_response_at = fields.Datetime("Respons pertama", readonly=True, copy=False)
    response_rule_id = fields.Many2one(
        "el.topup.monitor.rule", readonly=True,
        default=lambda self: self.env.ref("el_topup_ops.monitor_rule_ticket"),
    )
    response_due_at = fields.Datetime("Target respons", compute="_compute_response_due_at", store=True)
    can_assign = fields.Boolean(compute="_compute_permissions")
    closed_at = fields.Datetime("Waktu selesai", readonly=True, copy=False)
    last_followup_at = fields.Datetime("Tindak lanjut terakhir", required=True, readonly=True, copy=False)
    can_guide = fields.Boolean(compute="_compute_permissions")
    can_handle = fields.Boolean(compute="_compute_permissions")

    @api.depends("state", "escalation_request_id.can_decide")
    @api.depends_context("uid")
    def _compute_permissions(self):
        for ticket in self:
            group = GUIDANCE_GROUPS.get(ticket.state)
            ticket.can_guide = bool(group and self.env.user.has_group(group))
            if ticket.escalation_request_id:
                ticket.can_guide = ticket.escalation_request_id.can_decide
            ticket.can_assign = (
                ticket.state != "closed" and self.env.user.has_group("el_topup_ops.group_manager")
            )
            ticket.can_handle = (
                ticket.state != "closed" and self.env.user.has_group("el_topup_ops.group_cs")
            )

    @api.depends("priority", "received_at", "create_date", "response_rule_id",
                 "response_rule_id.response_minutes_low", "response_rule_id.response_minutes_medium",
                 "response_rule_id.response_minutes_high", "response_rule_id.response_minutes_urgent")
    def _compute_response_due_at(self):
        labels = {"0": "low", "1": "medium", "2": "high", "3": "urgent"}
        rule = self.env.ref("el_topup_ops.monitor_rule_ticket", raise_if_not_found=False)
        for ticket in self:
            start = ticket.received_at or ticket.create_date
            settings = ticket.response_rule_id or rule
            minutes = settings[f"response_minutes_{labels[ticket.priority]}"] if settings and ticket.priority else 0
            ticket.response_due_at = start + timedelta(minutes=minutes) if start and minutes else False

    @api.constrains("assignee_id")
    def _check_assignee(self):
        eligible = self.env.ref("el_topup_ops.group_cs").sudo().users
        for ticket in self:
            if ticket.assignee_id not in eligible:
                raise ValidationError(_("Penanggung jawab tiket harus berperan sebagai Admin Customer Service."))

    @api.model_create_multi
    def create(self, vals_list):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        self._check_cs()
        for vals in vals_list:
            if "response_due_at" in vals or "default_response_due_at" in self.env.context:
                raise UserError(_("Target respons dihitung otomatis dari waktu penerimaan dan prioritas."))
            vals.setdefault("received_at", fields.Datetime.now())
            vals.update(
                state="new", last_followup_at=fields.Datetime.now(), escalation_note=False,
                guidance=False, guidance_by=False, closed_at=False, first_response_at=False, escalation_request_id=False,
                response_rule_id=self.env.ref("el_topup_ops.monitor_rule_ticket").id,
            )
        return super().create(vals_list)

    def write(self, vals):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        if {"state", "escalation_note", "guidance", "guidance_by", "closed_at", "last_followup_at",
            "escalation_request_id", "escalation_ids", "response_rule_id", "response_due_at", "first_response_at"}.intersection(vals):
            raise UserError(_("Gunakan tindakan di formulir untuk memperbarui alur tiket."))
        if {"name", "order_id", "category", "priority", "assignee_id", "description", "progress", "outcome", "received_at"}.intersection(vals):
            manager_assignment = set(vals) == {"assignee_id"} and self.env.user.has_group("el_topup_ops.group_manager")
            if not manager_assignment:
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
        self._update_ticket(state="handling", first_response_at=fields.Datetime.now())
        return True

    def action_close(self):
        self._check_ticket_write()
        self._check_cs()
        if self.state != "handling" or not (self.outcome or "").strip():
            raise UserError(_("Isi hasil penanganan dan selesaikan eskalasi sebelum menutup tiket."))
        if self.category != "general" and not self.guidance:
            raise UserError(_("Keluhan khusus atau mendesak harus memperoleh arahan sebelum ditutup."))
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
        self.flush_recordset()
        self.env.cr.execute("SELECT id FROM el_topup_ticket WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        self._check_escalation()
        rule = self.env["el.topup.approval.type"].sudo().search([
            ("escalation_category", "=", self.category),
        ], limit=1)
        if not rule:
            raise ValidationError(_("Atur matriks persetujuan untuk kategori eskalasi ini."))
        requests = self.env["el.topup.request"].sudo()
        pending = requests.search([("source_ticket_id", "=", self.id), ("state", "=", "submitted")], limit=1)
        if pending:
            raise UserError(_("Tiket masih memiliki pengajuan eskalasi yang menunggu keputusan."))
        request = requests.create({
            "name": _("Eskalasi: %s", self.name), "approval_type_id": rule.id,
            "source_ticket_id": self.id, "order_id": self.order_id.id,
            "description": self.description, "reason": note,
        })
        _role, eligible = request._eligible_approvers()
        primary = rule.primary_approver_id & eligible
        request.approver_id = primary or eligible.sorted("id")[:1]
        request.substitute_approver_id = rule.substitute_approver_id & (eligible - request.approver_id)
        request.action_submit()
        state = "manager" if self.category == "special" else "owner"
        self._update_ticket(
            state=state, escalation_note=note, guidance=False, guidance_by=False,
            escalation_request_id=request.id,
        )
        self.message_post(body=_("Permintaan arahan: %s", note))

    def _guide(self, note):
        self._check_guidance()
        if self.escalation_request_id:
            self.escalation_request_id._decide("approve", note)
        else:
            # Tickets created before linked escalation requests retain their original flow.
            self.message_post(body=_("Arahan penanganan: %s", note))
            self._update_ticket(state="handling", guidance=note, guidance_by=self.env.uid)

    def _update_ticket(self, **vals):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        return super().write(dict(vals, last_followup_at=fields.Datetime.now()))
