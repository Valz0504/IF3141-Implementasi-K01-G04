from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


ORDER_DETAIL_GROUPS = (
    "el_topup_ops.group_itemku,el_topup_ops.group_manager,el_topup_ops.group_owner"
)
ORDER_STATES = [
    ("new", "Baru"),
    ("processing", "Diproses"),
    ("meeting", "Menunggu Pertemuan"),
    ("fulfilled", "Selesai"),
]


class ElTopupOrder(models.Model):
    _name = "el.topup.order"
    _description = "Pesanan Itemku"
    _inherit = ["mail.thread"]
    _rec_name = "transaction_ref"
    _order = "last_followup_at desc, id desc"

    transaction_ref = fields.Char("ID transaksi Itemku", required=True, tracking=True, copy=False)
    product_type = fields.Selection(
        [("robux", "Robux"), ("item", "Item in-game")], string="Jenis produk",
        required=True, tracking=True,
    )
    product_name = fields.Char("Nama produk", tracking=True, groups=ORDER_DETAIL_GROUPS)
    quantity = fields.Integer("Jumlah pesanan", default=1, tracking=True, groups=ORDER_DETAIL_GROUPS)
    can_edit = fields.Boolean(compute="_compute_permissions")
    can_assign = fields.Boolean(compute="_compute_permissions")
    buyer = fields.Char("Akun pembeli", required=True, tracking=True, groups=ORDER_DETAIL_GROUPS)
    assignee_id = fields.Many2one(
        "res.users", string="Penanggung jawab", required=True, tracking=True, ondelete="restrict",
        domain=lambda self: [("groups_id", "in", [self.env.ref("el_topup_ops.group_itemku").id])],
        default=lambda self: self.env.user if self.env.user.has_group("el_topup_ops.group_itemku") else False,
    )
    state = fields.Selection(
        ORDER_STATES, string="Status pesanan", default="new", required=True, readonly=True, tracking=True,
    )
    itemku_at = fields.Datetime("Waktu pesanan muncul di Itemku", tracking=True, groups=ORDER_DETAIL_GROUPS)
    obstacle = fields.Text("Kendala terkini", tracking=True, groups=ORDER_DETAIL_GROUPS)
    outcome = fields.Text("Hasil pemenuhan", tracking=True, groups=ORDER_DETAIL_GROUPS)
    last_followup_at = fields.Datetime("Tindak lanjut terakhir", required=True, readonly=True, copy=False)
    fulfilled_at = fields.Datetime("Waktu selesai", readonly=True, copy=False)
    schedule_ids = fields.One2many(
        "el.topup.delivery.schedule", "order_id", string="Riwayat jadwal", groups=ORDER_DETAIL_GROUPS,
    )
    next_meeting_at = fields.Datetime(
        "Jadwal terkini", compute="_compute_next_meeting_at", groups=ORDER_DETAIL_GROUPS,
    )

    _sql_constraints = [
        ("transaction_ref_unique", "unique(transaction_ref)", "ID transaksi Itemku sudah tercatat."),
    ]

    @api.depends("state")
    @api.depends_context("uid")
    def _compute_permissions(self):
        for order in self:
            order.can_edit = order.state != "fulfilled" and self.env.user.has_group("el_topup_ops.group_itemku")
            order.can_assign = order.state != "fulfilled" and (
                order.can_edit or self.env.user.has_group("el_topup_ops.group_manager")
            )

    @api.constrains("quantity")
    def _check_quantity(self):
        if any(order.quantity <= 0 for order in self):
            raise ValidationError(_("Jumlah pesanan harus lebih besar dari nol."))

    @api.depends("schedule_ids.version", "schedule_ids.meeting_at")
    def _compute_next_meeting_at(self):
        for order in self:
            latest = order.schedule_ids.sorted("version", reverse=True)[:1]
            order.next_meeting_at = latest.meeting_at

    @api.constrains("assignee_id")
    def _check_assignee(self):
        eligible = self.env.ref("el_topup_ops.group_itemku").sudo().users
        for order in self:
            if order.assignee_id not in eligible:
                raise ValidationError(_("Penanggung jawab pesanan harus berperan sebagai Admin Itemku."))

    @api.model_create_multi
    def create(self, vals_list):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        self._check_operator()
        for vals in vals_list:
            if "transaction_ref" in vals:
                vals["transaction_ref"] = (vals["transaction_ref"] or "").strip().upper()
            vals.update(state="new", last_followup_at=fields.Datetime.now(), fulfilled_at=False)
        return super().create(vals_list)

    def write(self, vals):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        business_fields = {"transaction_ref", "product_type", "product_name", "quantity", "buyer", "assignee_id",
                           "itemku_at", "obstacle", "outcome"}
        if {"state", "last_followup_at", "fulfilled_at", "schedule_ids"}.intersection(vals):
            raise UserError(_("Gunakan tindakan di formulir untuk memperbarui alur pesanan."))
        if business_fields.intersection(vals):
            manager_assignment = set(vals) == {"assignee_id"} and self.env.user.has_group("el_topup_ops.group_manager")
            if not manager_assignment:
                self._check_operator()
            if any(order.state == "fulfilled" for order in self):
                raise UserError(_("Pesanan selesai hanya dapat dilihat."))
            vals = dict(vals, last_followup_at=fields.Datetime.now())
            if "transaction_ref" in vals:
                vals["transaction_ref"] = (vals["transaction_ref"] or "").strip().upper()
            if "product_type" in vals and any(
                order.schedule_ids and order.product_type != vals["product_type"] for order in self
            ):
                raise UserError(_("Jenis produk tidak dapat diubah setelah jadwal dibuat."))
        return super().write(vals)

    def _check_operator(self):
        if not self.env.user.has_group("el_topup_ops.group_itemku"):
            raise AccessError(_("Hanya Admin Itemku yang dapat mengubah pesanan."))

    def _check_order_write(self):
        self.ensure_one()
        self._check_operator()
        self.check_access_rights("write")
        self.check_access_rule("write")

    def action_start(self):
        self._check_order_write()
        if self.state != "new":
            raise UserError(_("Hanya pesanan baru yang dapat mulai diproses."))
        self._set_order_state("processing")
        return True

    def action_complete(self):
        self._check_order_write()
        expected = "meeting" if self.product_type == "item" else "processing"
        if self.state != expected or not (self.outcome or "").strip():
            raise UserError(_("Selesaikan tahapan pesanan dan isi hasil pemenuhan terlebih dahulu."))
        self._set_order_state("fulfilled")
        return True

    def _set_order_state(self, state):
        self = self.with_context(tracking_disable=False, mail_notrack=False, mail_create_nolog=False)
        now = fields.Datetime.now()
        vals = {"state": state, "last_followup_at": now}
        if state == "fulfilled":
            vals["fulfilled_at"] = now
        return super().write(vals)

    def action_schedule(self):
        self._check_order_write()
        if self.product_type != "item" or self.state not in ("processing", "meeting"):
            raise UserError(_("Jadwal hanya tersedia untuk pesanan item yang sedang diproses."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Jadwalkan Ulang") if self.schedule_ids else _("Tambah Jadwal Penyerahan"),
            "res_model": "el.topup.delivery.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_order_id": self.id},
        }


class ElTopupDeliverySchedule(models.Model):
    _name = "el.topup.delivery.schedule"
    _description = "Versi Jadwal Penyerahan"
    _order = "version desc"

    order_id = fields.Many2one("el.topup.order", required=True, ondelete="cascade")
    version = fields.Integer("Versi", required=True, readonly=True)
    meeting_at = fields.Datetime("Waktu pertemuan", required=True)
    coordination = fields.Text("Catatan koordinasi", required=True)
    change_reason = fields.Text("Alasan perubahan")

    _sql_constraints = [
        ("order_version_unique", "unique(order_id, version)", "Versi jadwal ini sudah tercatat."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        schedules = self.browse()
        for vals in vals_list:
            order = self.env["el.topup.order"].browse(vals.get("order_id"))
            order._check_order_write()
            # Every version also updates its order, so concurrent edits retry on the same row.
            self.env.cr.execute("SELECT id FROM el_topup_order WHERE id = %s FOR UPDATE", [order.id])
            if order.product_type != "item" or order.state not in ("processing", "meeting"):
                raise UserError(_("Jadwal hanya tersedia untuk pesanan item yang sedang diproses."))
            latest = self.search([("order_id", "=", order.id)], limit=1)
            if latest and not (vals.get("change_reason") or "").strip():
                raise ValidationError(_("Isi alasan perubahan untuk menjadwalkan ulang."))
            if not (vals.get("coordination") or "").strip():
                raise ValidationError(_("Isi catatan koordinasi pertemuan."))
            version = latest.version + 1 if latest else 1
            schedule = super().create(dict(vals, version=version))
            order._set_order_state("meeting")
            order.message_post(body=_("Jadwal penyerahan versi %s dicatat.", version))
            schedules += schedule
        return schedules
