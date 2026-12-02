from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


REQUEST_STATES = [
    ("draft", "Draf"),
    ("submitted", "Menunggu Persetujuan"),
    ("approved", "Disetujui"),
    ("rejected", "Ditolak"),
]
APPROVER_ROLES = [("manager", "Manajer Operasional"), ("owner", "Owner")]


class ElTopupApprovalType(models.Model):
    _name = "el.topup.approval.type"
    _description = "Jenis Pengajuan dan Kewenangan"
    _inherit = ["mail.thread"]

    name = fields.Char("Jenis pengajuan", required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    manager_enabled = fields.Boolean("Manajer boleh memutuskan", tracking=True)
    manager_limit = fields.Float("Batas nilai Manajer (Rp)", digits=(16, 2), tracking=True)
    escalation_category = fields.Selection(
        [("special", "Khusus"), ("urgent", "Mendesak dan serius")],
        string="Kategori eskalasi", tracking=True,
    )
    primary_approver_id = fields.Many2one(
        "res.users", string="Penyetuju utama", tracking=True, ondelete="restrict",
    )
    substitute_approver_id = fields.Many2one(
        "res.users", string="Penyetuju pengganti", tracking=True, ondelete="restrict",
    )

    _sql_constraints = [
        ("approval_type_unique", "unique(name)", "Jenis pengajuan sudah tercatat."),
        ("nonnegative_limit", "check(manager_limit >= 0)", "Batas nilai harus nol atau lebih."),
        ("distinct_approvers", "check(primary_approver_id != substitute_approver_id)",
         "Penyetuju utama dan pengganti harus berbeda."),
        ("unique_escalation_category", "unique(escalation_category)",
         "Setiap kategori eskalasi hanya memiliki satu aturan."),
    ]

    @api.constrains("primary_approver_id", "substitute_approver_id", "escalation_category")
    def _check_approvers(self):
        for rule in self:
            for user in rule.primary_approver_id | rule.substitute_approver_id:
                role = "owner" if rule.escalation_category == "urgent" else "manager"
                allowed = user.has_group(f"el_topup_ops.group_{role}")
                if not rule.escalation_category:
                    allowed = allowed or user.has_group("el_topup_ops.group_owner")
                if not user.active or not allowed:
                    raise ValidationError(_("Pilih penyetuju aktif dengan peran yang sesuai."))


class ElTopupRequest(models.Model):
    _name = "el.topup.request"
    _description = "Pengajuan Operasional"
    _inherit = ["mail.thread"]
    _order = "last_followup_at desc, id desc"

    name = fields.Char("Judul pengajuan", required=True, tracking=True)
    approval_type_id = fields.Many2one(
        "el.topup.approval.type", string="Jenis pengajuan", required=True, ondelete="restrict", tracking=True,
    )
    order_id = fields.Many2one("el.topup.order", string="Referensi pesanan", ondelete="restrict", tracking=True)
    source_ticket_id = fields.Many2one(
        "el.topup.ticket", string="Tiket sumber", readonly=True, ondelete="restrict", copy=False,
    )
    requester_id = fields.Many2one(
        "res.users", string="Pengaju", required=True, readonly=True, ondelete="restrict", copy=False,
        default=lambda self: self.env.user,
    )
    approver_id = fields.Many2one("res.users", string="Penyetuju", tracking=True, ondelete="restrict", copy=False)
    substitute_approver_id = fields.Many2one(
        "res.users", string="Penyetuju pengganti", tracking=True, ondelete="restrict", copy=False,
    )
    substitute_active = fields.Boolean("Pengganti aktif", readonly=True, tracking=True, copy=False)
    active_approver_id = fields.Many2one(
        "res.users", string="Penyetuju aktif", compute="_compute_permissions",
    )
    submitted_role = fields.Selection(APPROVER_ROLES, readonly=True, copy=False)
    required_role = fields.Selection(APPROVER_ROLES, string="Kewenangan penyetuju", compute="_compute_route")
    eligible_approver_ids = fields.Many2many("res.users", compute="_compute_route")
    description = fields.Text("Uraian kebutuhan", required=True, tracking=True)
    reason = fields.Text("Alasan pengajuan", required=True, tracking=True)
    quantity = fields.Float("Jumlah", tracking=True)
    amount = fields.Float("Nilai (Rp)", digits=(16, 2), tracking=True)
    state = fields.Selection(
        REQUEST_STATES, string="Status pengajuan", default="draft", required=True, readonly=True, tracking=True,
    )
    submitted_at = fields.Datetime("Waktu dikirim", readonly=True, copy=False)
    decision_by = fields.Many2one("res.users", string="Pemutus", readonly=True, copy=False, ondelete="restrict")
    decision_at = fields.Datetime("Waktu keputusan", readonly=True, copy=False)
    decision_note = fields.Text("Catatan keputusan", readonly=True, copy=False)
    last_followup_at = fields.Datetime("Tindak lanjut terakhir", required=True, readonly=True, copy=False)
    can_edit = fields.Boolean(compute="_compute_permissions")
    can_decide = fields.Boolean(compute="_compute_permissions")
    can_activate_substitute = fields.Boolean(compute="_compute_permissions")

    _sql_constraints = [
        ("nonnegative_quantity", "check(quantity >= 0)", "Jumlah harus nol atau lebih."),
        ("nonnegative_amount", "check(amount >= 0)", "Nilai harus nol atau lebih."),
        ("distinct_approvers", "check(approver_id != substitute_approver_id)",
         "Penyetuju utama dan pengganti harus berbeda."),
    ]

    @api.depends("requester_id", "approver_id", "substitute_approver_id", "substitute_active",
                 "state", "submitted_role")
    @api.depends_context("uid")
    def _compute_permissions(self):
        for request in self:
            active = request.substitute_approver_id if request.substitute_active else request.approver_id
            request.active_approver_id = active
            request.can_edit = request.state == "draft" and request.requester_id == self.env.user
            request.can_decide = (
                request.state == "submitted" and active == self.env.user
                and request.requester_id != self.env.user and request.submitted_role
                and self.env.user.has_group(f"el_topup_ops.group_{request.submitted_role}")
            )
            request.can_activate_substitute = (
                request.state == "submitted" and request.substitute_approver_id and not request.substitute_active
                and (request.approver_id == self.env.user or self.env.user.has_group("el_topup_ops.group_owner"))
            )

    @api.depends("approval_type_id.manager_enabled", "approval_type_id.manager_limit",
                 "approval_type_id.escalation_category", "amount", "requester_id",
                 "submitted_role", "approver_id", "substitute_approver_id")
    def _compute_route(self):
        for request in self:
            if request.submitted_role:
                role = request.submitted_role
                eligible = request.approver_id | request.substitute_approver_id
            else:
                role, eligible = request._eligible_approvers()
            request.required_role = role
            request.eligible_approver_ids = eligible

    def _eligible_approvers(self):
        requester = self.requester_id or self.env.user
        manager_can_decide = (
            not requester.has_group("el_topup_ops.group_manager")
            and self.approval_type_id.manager_enabled
            and 0 < self.amount <= self.approval_type_id.manager_limit
        )
        role = "manager" if manager_can_decide else "owner"
        if self.approval_type_id.escalation_category:
            role = "manager" if self.approval_type_id.escalation_category == "special" else "owner"
        eligible = self.env.ref(f"el_topup_ops.group_{role}").sudo().users
        return role, eligible.filtered(lambda user: user.active and user != requester)

    @api.onchange("approval_type_id", "amount", "approver_id")
    def _onchange_route(self):
        _role, eligible = self._eligible_approvers()
        if self.approver_id not in eligible:
            self.approver_id = self.approval_type_id.primary_approver_id & eligible
        if self.substitute_approver_id not in eligible or self.substitute_approver_id == self.approver_id:
            self.substitute_approver_id = (
                self.approval_type_id.substitute_approver_id & (eligible - self.approver_id)
            )

    @api.model_create_multi
    def create(self, vals_list):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        for vals in vals_list:
            internal_escalation = self.env.su and vals.get("source_ticket_id")
            if not internal_escalation and not any(self.env.user.has_group(group) for group in (
                "el_topup_ops.group_itemku", "el_topup_ops.group_manager",
            )):
                raise AccessError(_("Hanya Admin Itemku dan Manajer Operasional yang dapat mengajukan."))
            if vals.get("source_ticket_id") and not internal_escalation:
                raise AccessError(_("Buat pengajuan eskalasi melalui tiket keluhan."))
            vals.update(
                requester_id=self.env.uid, state="draft", submitted_at=False, submitted_role=False,
                substitute_active=False, decision_by=False, decision_at=False, decision_note=False,
                last_followup_at=fields.Datetime.now(),
            )
        return super().create(vals_list)

    def write(self, vals):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        protected = {"requester_id", "source_ticket_id", "state", "submitted_at", "submitted_role",
                     "substitute_active", "decision_by", "decision_at", "decision_note", "last_followup_at"}
        if protected.intersection(vals):
            raise UserError(_("Gunakan tindakan di formulir untuk memperbarui alur pengajuan."))
        business = {"name", "approval_type_id", "order_id", "approver_id", "substitute_approver_id",
                    "description", "reason", "quantity", "amount"}
        if business.intersection(vals):
            if any(not request.can_edit for request in self):
                raise AccessError(_("Hanya pengaju yang dapat mengubah drafnya sendiri."))
            vals = dict(vals, last_followup_at=fields.Datetime.now())
        return super().write(vals)

    def _check_request_write(self):
        self.ensure_one()
        self.check_access_rights("write")
        self.check_access_rule("write")

    def action_submit(self):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        self._check_request_write()
        if not self.can_edit:
            raise AccessError(_("Hanya pengaju yang dapat mengirim drafnya sendiri."))
        if not self.approval_type_id.active:
            raise ValidationError(_("Jenis pengajuan sudah diarsipkan."))
        if not (self.description or "").strip() or not (self.reason or "").strip():
            raise ValidationError(_("Isi uraian dan alasan pengajuan."))
        if self.source_ticket_id:
            if (self.source_ticket_id.category != self.approval_type_id.escalation_category
                    or self.order_id != self.source_ticket_id.order_id):
                raise ValidationError(_("Jenis eskalasi dan pesanan harus sesuai tiket sumber."))
        elif self.approval_type_id.escalation_category:
            raise ValidationError(_("Pengajuan eskalasi dibuat melalui tiket keluhan."))
        elif not (self.quantity > 0 or self.amount > 0):
            raise ValidationError(_("Isi jumlah atau nilai yang lebih besar dari nol."))
        role, eligible = self._eligible_approvers()
        if self.approver_id not in eligible:
            raise ValidationError(_("Pilih penyetuju sesuai matriks kewenangan."))
        if self.substitute_approver_id and (
            self.substitute_approver_id not in eligible or self.substitute_approver_id == self.approver_id
        ):
            raise ValidationError(_("Pengganti harus berbeda dan memiliki kewenangan yang sama."))
        super().write({
            "state": "submitted", "submitted_role": role,
            "submitted_at": fields.Datetime.now(), "last_followup_at": fields.Datetime.now(),
        })
        return True

    def action_approve(self):
        return self._note_action("approve", _("Setujui Pengajuan"))

    def action_reject(self):
        return self._note_action("reject", _("Tolak Pengajuan"))

    def action_activate_substitute(self):
        self._check_request_write()
        if not self.can_activate_substitute:
            raise AccessError(_("Hanya Owner atau penyetuju utama yang dapat mengaktifkan pengganti."))
        return self._note_action("substitute", _("Aktifkan Penyetuju Pengganti"))

    def _lock_pending(self):
        self._check_request_write()
        self.flush_recordset()
        self.env.cr.execute("SELECT id FROM el_topup_request WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        if self.state != "submitted":
            raise AccessError(_("Pengajuan sudah diputuskan atau belum dikirim."))

    def _check_decision(self):
        self._lock_pending()
        if not self.can_decide or not self.env.user.active:
            raise AccessError(_("Keputusan hanya dapat dibuat sekali oleh penyetuju aktif yang ditunjuk."))

    def _note_action(self, operation, title):
        if operation != "substitute":
            self._check_decision()
        return {
            "type": "ir.actions.act_window", "name": title,
            "res_model": "el.topup.note.wizard", "view_mode": "form", "target": "new",
            "context": {"default_request_id": self.id, "default_operation": operation},
        }

    def _activate_substitute(self, note):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        self._lock_pending()
        if not (note or "").strip() or not self.can_activate_substitute:
            raise AccessError(_("Aktivasi pengganti memerlukan kewenangan dan alasan."))
        substitute = self.substitute_approver_id
        if (not substitute.active or substitute == self.requester_id
                or not substitute.has_group(f"el_topup_ops.group_{self.submitted_role}")):
            raise ValidationError(_("Pengganti sudah tidak memiliki kewenangan yang diperlukan."))
        self.message_post(body=_("Pengganti diaktifkan: %s. Alasan: %s", substitute.name, note))
        super().write({"substitute_active": True, "last_followup_at": fields.Datetime.now()})

    def _decide(self, operation, note):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        self._check_decision()
        if operation not in ("approve", "reject") or not (note or "").strip():
            raise ValidationError(_("Isi tindakan dan catatan keputusan."))
        self.message_post(body=_("Catatan keputusan: %s", note))
        super().write({
            "state": "approved" if operation == "approve" else "rejected",
            "decision_note": note, "decision_by": self.env.uid,
            "decision_at": fields.Datetime.now(), "last_followup_at": fields.Datetime.now(),
        })
        if self.source_ticket_id:
            ticket = self.source_ticket_id.sudo()
            if ticket.state not in ("manager", "owner") or ticket.escalation_request_id != self:
                raise UserError(_("Tiket sudah tidak menunggu keputusan pengajuan ini."))
            ticket.message_post(body=_("Arahan penanganan: %s", note))
            ticket._update_ticket(state="handling", guidance=note, guidance_by=self.env.uid)
