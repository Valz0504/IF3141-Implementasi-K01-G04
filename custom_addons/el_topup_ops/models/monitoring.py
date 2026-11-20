from odoo import _, fields, models, tools

from .order import ORDER_STATES
from .request import REQUEST_STATES
from .ticket import TICKET_PRIORITIES, TICKET_STATES


CASE_TYPES = [("order", "Pesanan"), ("ticket", "Keluhan"), ("request", "Pengajuan")]
WORK_STATES = list(dict(ORDER_STATES + TICKET_STATES + REQUEST_STATES).items())


class ElTopupMonitorRule(models.Model):
    _name = "el.topup.monitor.rule"
    _description = "Aturan Pemantauan"
    _inherit = ["mail.thread"]

    case_type = fields.Selection(CASE_TYPES, string="Jenis kasus", required=True, readonly=True)
    limit_minutes = fields.Integer("Batas tindak lanjut (menit)", required=True, tracking=True)
    response_minutes_low = fields.Integer("Respons prioritas Rendah (menit)", default=240, tracking=True)
    response_minutes_medium = fields.Integer("Respons prioritas Sedang (menit)", default=120, tracking=True)
    response_minutes_high = fields.Integer("Respons prioritas Tinggi (menit)", default=60, tracking=True)
    response_minutes_urgent = fields.Integer("Respons prioritas Mendesak (menit)", default=30, tracking=True)
    _rec_name = "case_type"
    _sql_constraints = [
        ("unique_case_type", "unique(case_type)", "Setiap jenis kasus hanya memiliki satu aturan."),
        ("positive_limit", "check(limit_minutes > 0)", "Batas tindak lanjut harus lebih besar dari nol."),
        ("positive_response_limits", "check(response_minutes_low > 0 AND response_minutes_medium > 0 "
         "AND response_minutes_high > 0 AND response_minutes_urgent > 0)",
         "Target respons harus lebih besar dari nol."),
    ]


class ElTopupWork(models.Model):
    _name = "el.topup.work"
    _description = "Pekerjaan Terbuka El Topup"
    _auto = False
    _order = "timeliness, due_at, id"
    _depends = {
        "el.topup.order": ("transaction_ref", "assignee_id", "state", "last_followup_at"),
        "el.topup.ticket": ("name", "assignee_id", "state", "priority", "last_followup_at"),
        "el.topup.request": ("name", "requester_id", "approver_id", "substitute_approver_id", "substitute_active", "state", "last_followup_at"),
        "el.topup.monitor.rule": ("case_type", "limit_minutes"),
    }

    name = fields.Char("Pekerjaan", readonly=True)
    source_id = fields.Integer(readonly=True)
    case_type = fields.Selection(CASE_TYPES, string="Jenis kasus", readonly=True)
    assignee_id = fields.Many2one("res.users", string="Petugas tindak lanjut", readonly=True)
    state = fields.Selection(WORK_STATES, string="Status operasional", readonly=True)
    priority = fields.Selection(TICKET_PRIORITIES, string="Prioritas", readonly=True)
    last_followup_at = fields.Datetime("Tindak lanjut terakhir", readonly=True)
    due_at = fields.Datetime("Batas berikutnya", readonly=True)
    timeliness = fields.Selection(
        [("on_time", "Dalam Batas"), ("late", "Tertunda")],
        string="Ketepatan waktu", readonly=True,
    )

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW el_topup_work AS (
                WITH cases AS (
                    SELECT id::bigint * 3 AS id, id AS source_id, transaction_ref AS name,
                           'order' AS case_type, assignee_id, state, NULL::varchar AS priority,
                           last_followup_at
                    FROM el_topup_order WHERE state != 'fulfilled'
                    UNION ALL
                    SELECT id::bigint * 3 + 1, id, name, 'ticket', assignee_id, state, priority,
                           last_followup_at
                    FROM el_topup_ticket WHERE state != 'closed'
                    UNION ALL
                    SELECT id::bigint * 3 + 2, id, name, 'request',
                           CASE WHEN state = 'draft' THEN requester_id
                                WHEN substitute_active THEN substitute_approver_id ELSE approver_id END,
                           state, NULL::varchar, last_followup_at
                    FROM el_topup_request WHERE state IN ('draft', 'submitted')
                ),
                deadlines AS (
                    SELECT cases.*, cases.last_followup_at
                           + make_interval(mins => rule.limit_minutes) AS due_at
                    FROM cases
                    JOIN el_topup_monitor_rule rule USING (case_type)
                )
                SELECT deadlines.*,
                       CASE WHEN CURRENT_TIMESTAMP AT TIME ZONE 'UTC' > due_at
                            THEN 'late' ELSE 'on_time' END AS timeliness
                FROM deadlines
            )
        """)

    def action_open_case(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        model = f"el.topup.{self.case_type}"
        record = self.env[model].browse(self.source_id)
        record.check_access_rights("read")
        record.check_access_rule("read")
        return {
            "type": "ir.actions.act_window", "name": record.display_name, "res_model": model,
            "res_id": record.id, "view_mode": "form", "target": "current",
        }
