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
    manager_enabled = fields.Boolean("Manajer boleh memutuskan", tracking=True)
    manager_limit = fields.Float("Batas nilai Manajer (Rp)", digits=(16, 2), tracking=True)

    _sql_constraints = [
        ("approval_type_unique", "unique(name)", "Jenis pengajuan sudah tercatat."),
        ("nonnegative_limit", "check(manager_limit >= 0)", "Batas nilai harus nol atau lebih."),
    ]


class ElTopupRequest(models.Model):
    _name = "el.topup.request"
    _description = "Pengajuan Operasional"
    _inherit = ["mail.thread"]
    _order = "last_followup_at desc, id desc"

    name = fields.Char("Judul pengajuan", required=True, tracking=True)
    approval_type_id = fields.Many2one(
        "el.topup.approval.type", string="Jenis pengajuan", required=True, ondelete="restrict", tracking=True,
    )
    order_id = fields.Many2one("el.topup.order", string="Referensi pesanan", ondelete="restrict")
    requester_id = fields.Many2one(
        "res.users", string="Pengaju", required=True, readonly=True, ondelete="restrict", copy=False,
        default=lambda self: self.env.user,
    )
    approver_id = fields.Many2one(
        "res.users", string="Penyetuju", tracking=True, ondelete="restrict", copy=False,
    )
    submitted_role = fields.Selection(APPROVER_ROLES, readonly=True, copy=False)
    required_role = fields.Selection(APPROVER_ROLES, string="Kewenangan penyetuju", compute="_compute_route")
    eligible_approver_ids = fields.Many2many("res.users", compute="_compute_route")
    description = fields.Text("Uraian kebutuhan", required=True)
    reason = fields.Text("Alasan pengajuan", required=True)
    quantity = fields.Float("Jumlah")
    amount = fields.Float("Nilai (Rp)", digits=(16, 2))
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

    _sql_constraints = [
        ("nonnegative_quantity", "check(quantity >= 0)", "Jumlah harus nol atau lebih."),
        ("nonnegative_amount", "check(amount >= 0)", "Nilai harus nol atau lebih."),
    ]

    @api.depends("requester_id", "approver_id", "state", "submitted_role")
    @api.depends_context("uid")
    def _compute_permissions(self):
        for request in self:
            request.can_edit = request.state == "draft" and request.requester_id == self.env.user
            request.can_decide = (
                request.state == "submitted"
                and request.approver_id == self.env.user
                and request.requester_id != self.env.user
                and request.submitted_role
                and self.env.user.has_group(f"el_topup_ops.group_{request.submitted_role}")
            )

    @api.depends("approval_type_id.manager_enabled", "approval_type_id.manager_limit",
                 "amount", "requester_id", "submitted_role", "approver_id")
    def _compute_route(self):
        for request in self:
            if request.submitted_role:
                role, eligible = request.submitted_role, request.approver_id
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
        eligible = self.env.ref(f"el_topup_ops.group_{role}").sudo().users
        return role, eligible.filtered(lambda user: user.active and user != requester)

    @api.onchange("approval_type_id", "amount")
    def _onchange_route(self):
        if self.approver_id and self.approver_id not in self.eligible_approver_ids:
            self.approver_id = False

    @api.model_create_multi
    def create(self, vals_list):
        if not any(self.env.user.has_group(group) for group in (
            "el_topup_ops.group_itemku", "el_topup_ops.group_manager",
        )):
            raise AccessError(_("Hanya Admin Itemku dan Manajer Operasional yang dapat mengajukan."))
        for vals in vals_list:
            vals.update(
                requester_id=self.env.uid, state="draft", submitted_at=False, submitted_role=False, decision_by=False,
                decision_at=False, decision_note=False, last_followup_at=fields.Datetime.now(),
            )
        return super().create(vals_list)

    def write(self, vals):
        if {"requester_id", "state", "submitted_at", "submitted_role", "decision_by", "decision_at",
            "decision_note", "last_followup_at"}.intersection(vals):
            raise UserError(_("Gunakan tindakan di formulir untuk memperbarui alur pengajuan."))
        if {"name", "approval_type_id", "order_id", "approver_id", "description", "reason",
            "quantity", "amount"}.intersection(vals):
            if any(not request.can_edit for request in self):
                raise AccessError(_("Hanya pengaju yang dapat mengubah drafnya sendiri."))
            vals = dict(vals, last_followup_at=fields.Datetime.now())
        return super().write(vals)

    def _check_request_write(self):
        self.ensure_one()
        self.check_access_rights("write")
        self.check_access_rule("write")

    def action_submit(self):
        self._check_request_write()
        if not self.can_edit:
            raise AccessError(_("Hanya pengaju yang dapat mengirim drafnya sendiri."))
        if not (self.description or "").strip() or not (self.reason or "").strip():
            raise ValidationError(_("Isi uraian dan alasan pengajuan."))
        if not (self.quantity > 0 or self.amount > 0):
            raise ValidationError(_("Isi jumlah atau nilai yang lebih besar dari nol."))
        role, eligible = self._eligible_approvers()
        if self.approver_id not in eligible:
            raise ValidationError(_("Pilih penyetuju sesuai matriks kewenangan."))
        now = fields.Datetime.now()
        super().write({
            "state": "submitted", "submitted_role": role, "submitted_at": now, "last_followup_at": now,
        })
        return True

    def action_approve(self):
        return self._decision_action("approve", _("Setujui Pengajuan"))

    def action_reject(self):
        return self._decision_action("reject", _("Tolak Pengajuan"))

    def _check_decision(self):
        self._check_request_write()
        if not self.can_decide:
            raise AccessError(_("Keputusan hanya dapat dibuat sekali oleh penyetuju yang ditunjuk."))

    def _decision_action(self, operation, title):
        self._check_decision()
        return {
            "type": "ir.actions.act_window", "name": title,
            "res_model": "el.topup.note.wizard", "view_mode": "form", "target": "new",
            "context": {"default_request_id": self.id, "default_operation": operation},
        }

    def _decide(self, operation, note):
        self._check_decision()
        now = fields.Datetime.now()
        self.flush_recordset(["state", "approver_id", "requester_id"])
        self.message_post(body=_("Catatan keputusan: %s", note))
        super().write({
            "state": "approved" if operation == "approve" else "rejected",
            "decision_note": note,
            "decision_by": self.env.uid,
            "decision_at": now,
            "last_followup_at": now,
        })
