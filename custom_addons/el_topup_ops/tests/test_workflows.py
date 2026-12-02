from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user


class TestElTopupWorkflows(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_env = cls.env(context=dict(cls.env.context, no_reset_password=True))
        cls.itemku = new_test_user(test_env, login="i7_itemku", groups="el_topup_ops.group_itemku")
        cls.other_itemku = new_test_user(test_env, login="i7_other_itemku", groups="el_topup_ops.group_itemku")
        cls.cs = new_test_user(test_env, login="i7_cs", groups="el_topup_ops.group_cs")
        cls.manager = new_test_user(test_env, login="i7_manager", groups="el_topup_ops.group_manager")
        cls.owner = new_test_user(test_env, login="i7_owner", groups="el_topup_ops.group_owner")
        for category, approver in (("special", cls.manager), ("urgent", cls.owner)):
            cls.env.ref(f"el_topup_ops.approval_type_escalation_{category}").write({
                "primary_approver_id": approver.id, "substitute_approver_id": False,
            })

    def _order(self, ref="IK-TEST-001", product_type="item"):
        return self.env["el.topup.order"].with_user(self.itemku).create({
            "transaction_ref": ref, "product_type": product_type, "buyer": "test_buyer",
        })

    def _ticket(self, order, category="special"):
        return self.env["el.topup.ticket"].with_user(self.cs).create({
            "name": "Jadwal terlewat", "order_id": order.id, "category": category,
            "description": "Pembeli minta jadwal pengganti.",
        })

    def _request(self, requester=None, amount=250000, approver=None):
        return self.env["el.topup.request"].with_user(requester or self.itemku).create({
            "name": "Tambah stok Robux",
            "approval_type_id": self.env.ref("el_topup_ops.approval_type_stock").id,
            "description": "Stok untuk memenuhi pesanan.", "reason": "Stok rendah.",
            "amount": amount, "approver_id": (approver or self.manager).id,
        })

    def _confirm_note(self, action, user, note):
        return self.env["el.topup.note.wizard"].with_user(user).with_context(
            **action["context"],
        ).create({"note": note}).action_confirm()

    def test_order_reference_schedule_and_completion(self):
        order = self._order(" ik-test-001 ")
        self.assertEqual(order.transaction_ref, "IK-TEST-001")
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self._order()
        self.assertEqual(order.with_user(self.cs).display_name, "IK-TEST-001")
        with self.assertRaises(AccessError):
            order.with_user(self.cs).read(["buyer"])
        with self.assertRaises(UserError):
            order.action_schedule()
        order.action_start()

        def schedule(hour_offset, reason=False):
            action = order.action_schedule()
            self.env["el.topup.delivery.wizard"].with_user(self.itemku).with_context(
                **action["context"],
            ).create({
                "meeting_at": fields.Datetime.now() + timedelta(hours=hour_offset),
                "coordination": "Bertemu di lobi permainan.", "change_reason": reason,
            }).action_save()

        schedule(2)
        self.assertEqual(order.state, "meeting")
        with self.assertRaises(ValidationError):
            schedule(3)
        schedule(3, "Pembeli meminta jam baru.")
        latest_first = order.schedule_ids.sorted("version", reverse=True)
        self.assertEqual(latest_first.mapped("version"), [2, 1])
        self.assertEqual(order.next_meeting_at, latest_first[0].meeting_at)
        with self.assertRaises(AccessError):
            order.schedule_ids[0].write({"change_reason": "Ubah histori"})
        with self.assertRaises(UserError):
            order.action_complete()
        order.outcome = "Item diterima."
        order.action_complete()
        self.assertTrue(order.fulfilled_at)

        robux = self._order("IK-TEST-002", "robux")
        robux.action_start()
        with self.assertRaises(UserError):
            robux.action_schedule()
        robux.outcome = "Robux telah terkirim."
        robux.action_complete()
        self.assertEqual(robux.state, "fulfilled")

    def test_ticket_escalation_respects_roles_and_closure(self):
        order = self._order()
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self._ticket(self.env["el.topup.order"])
        for category, reviewer, wrong_reviewer, expected in [
            ("special", self.manager, self.owner, "manager"),
            ("urgent", self.owner, self.manager, "owner"),
        ]:
            ticket = self._ticket(order, category)
            ticket.action_start()
            ticket.outcome = "Hasil sudah diisi tetapi belum memperoleh arahan."
            with self.assertRaises(UserError):
                ticket.action_close()
            self.assertEqual(ticket.state, "handling")
            self._confirm_note(ticket.action_escalate(), self.cs, "Mohon arahan tindak lanjut.")
            self.assertEqual(ticket.state, expected)
            with self.assertRaises(AccessError):
                ticket.with_user(wrong_reviewer).action_guide()
            with self.assertRaises(UserError):
                ticket.action_close()
            self._confirm_note(ticket.with_user(reviewer).action_guide(), reviewer, "Hubungi pembeli.")
            self.assertEqual(ticket.state, "handling")
            self.assertEqual(ticket.guidance_by, reviewer)
            ticket.outcome = "Pembeli menerima solusi."
            ticket.action_close()
            self.assertEqual(ticket.state, "closed")
        general = self._ticket(order, "general")
        general.action_start()
        with self.assertRaises(UserError):
            general.action_escalate()
        general.outcome = "Keluhan umum selesai sesuai SOP."
        general.action_close()
        self.assertEqual(general.state, "closed")

    def test_approval_scope_matrix_and_one_final_decision(self):
        request = self._request()
        self.assertEqual(request.required_role, "manager")
        self.assertFalse(request.with_user(self.other_itemku).search([("id", "=", request.id)]))
        with self.assertRaises(AccessError):
            request.with_user(self.other_itemku).read(["name"])
        request.action_submit()
        with self.assertRaises(AccessError):
            request.with_user(self.owner).action_approve()
        with self.assertRaises(UserError):
            request.write({"state": "approved"})
        approval = request.with_user(self.manager).action_approve()
        with self.assertRaises(ValidationError):
            self._confirm_note(approval, self.manager, "   ")
        self._confirm_note(approval, self.manager, "Disetujui sesuai batas pengadaan.")
        self.assertEqual(request.state, "approved")
        self.assertEqual(request.decision_by, self.manager)
        self.assertTrue(request.decision_at)
        with self.assertRaises(AccessError):
            self._confirm_note(approval, self.manager, "Coba putuskan lagi.")

        above_limit = self._request(amount=1500000)
        self.assertEqual(above_limit.required_role, "owner")
        with self.assertRaises(ValidationError):
            above_limit.action_submit()
        from_manager = self._request(requester=self.manager)
        with self.assertRaises(ValidationError):
            from_manager.action_submit()
        from_manager.approver_id = self.owner
        from_manager.action_submit()
        rejection = from_manager.with_user(self.owner).action_reject()
        self._confirm_note(rejection, self.owner, "Tunda sampai data stok lengkap.")
        self.assertEqual(from_manager.state, "rejected")

    def test_monitoring_recalculates_deadlines_without_changing_status(self):
        order = self._order()
        ticket = self._ticket(order)
        request = self._request()
        request.action_submit()
        order.flush_recordset()
        self.cr.execute(
            "UPDATE el_topup_order SET last_followup_at = %s WHERE id = %s",
            [fields.Datetime.now() - timedelta(minutes=90), order.id],
        )
        order.invalidate_recordset(["last_followup_at"])

        work = self.env["el.topup.work"].with_user(self.manager)
        scope = [("name", "in", [order.transaction_ref, ticket.name, request.name])]
        self.assertEqual(set(work.search(scope).mapped("case_type")), {"order", "ticket", "request"})
        late = work.search(scope + [("timeliness", "=", "late")])
        self.assertEqual(late.mapped("source_id"), [order.id])
        self.assertEqual(late.state, "new")
        self.assertEqual(late.action_open_case()["res_id"], order.id)
        self.assertEqual(work.search(scope + [("case_type", "=", "ticket")]).source_id, ticket.id)
        self.assertEqual(work.search(scope + [("case_type", "=", "request")]).assignee_id, self.manager)
        rule = self.env.ref("el_topup_ops.monitor_rule_order").with_user(self.manager)
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            rule.limit_minutes = 0
        rule.limit_minutes = 100
        self.assertFalse(work.search(scope + [("timeliness", "=", "late")]))
        self.assertEqual(rule.write_uid, self.manager)
        with self.assertRaises(AccessError):
            work.with_user(self.itemku).search([])

    def test_user_role_selector_preserves_non_el_topup_permissions(self):
        self.owner.groups_id = [(4, self.env.ref("base.group_erp_manager").id)]
        user = self.other_itemku.with_user(self.owner)
        user.el_topup_role = "cs"
        self.assertTrue(user.has_group("el_topup_ops.group_cs"))
        self.assertFalse(user.has_group("el_topup_ops.group_itemku"))
        self.assertTrue(user.has_group("base.group_user"))
        with self.assertRaises(AccessError):
            user.with_user(self.itemku).write({"el_topup_role": "owner"})

    def test_owner_creates_and_archives_user_through_form(self):
        from odoo.tests import Form

        users = self.env["res.users"].with_user(self.owner).with_context(no_reset_password=True)
        self.assertFalse(users.check_access_rights("create", raise_exception=False))
        self.owner.groups_id = [(4, self.env.ref("base.group_erp_manager").id)]
        with Form(users, view="base.view_users_form") as form:
            form.name = "Pengguna baru"
            form.login = "i7_created_user@eltopup.test"
            form.el_topup_role = "itemku"
        user = form.record
        self.assertTrue(user.has_group("el_topup_ops.group_itemku"))
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            users.create({"name": "Login duplikat", "login": user.login})
        user.el_topup_role = "cs"
        self.assertTrue(user.has_group("el_topup_ops.group_cs"))
        self.assertFalse(user.has_group("el_topup_ops.group_itemku"))
        user.el_topup_role = "itemku"
        order = self.env["el.topup.order"].with_user(user).create({
            "transaction_ref": "IK-TEST-ARCHIVE", "product_type": "robux", "buyer": "test_buyer",
        })
        user.active = False
        self.assertFalse(self.env["res.users"].search([("id", "=", user.id)]))
        self.assertTrue(order.exists())
        self.assertEqual(order.assignee_id, user)

    def test_rescheduling_form_recomputes_after_default_order(self):
        from odoo.tests import Form

        order = self._order()
        order.action_start()
        action = order.action_schedule()
        with Form(self.env["el.topup.delivery.wizard"].with_user(self.itemku).with_context(**action["context"])) as form:
            self.assertFalse(form.rescheduling)
            form.meeting_at = fields.Datetime.now() + timedelta(hours=1)
            form.coordination = "Bertemu di lobi."
        form.record.action_save()
        action = order.action_schedule()
        with Form(self.env["el.topup.delivery.wizard"].with_user(self.itemku).with_context(**action["context"])) as form:
            self.assertTrue(form.rescheduling)
            form.meeting_at = fields.Datetime.now() + timedelta(hours=2)
            form.coordination = "Bertemu di lobi yang sama."
            form.change_reason = "Pembeli meminta waktu baru."
        form.record.action_save()
        self.assertEqual(len(order.schedule_ids), 2)

    def test_new_request_form_preserves_eligible_approver(self):
        from odoo.tests import Form

        stock = self.env.ref("el_topup_ops.approval_type_stock")
        stock.primary_approver_id = self.manager
        with Form(self.env["el.topup.request"].with_user(self.itemku)) as form:
            form.name = "Pengadaan melalui formulir"
            form.approval_type_id = stock
            form.amount = 250000
            self.assertEqual(form.approver_id, self.manager)
            form.amount = 1500000
            self.assertFalse(form.approver_id)
            form.approver_id = self.owner
            self.assertEqual(form.approver_id, self.owner)
            form.amount = 250000
            self.assertEqual(form.approver_id, self.manager)
            form.description = "Stok untuk memenuhi pesanan."
            form.reason = "Stok rendah."
        request = form.record
        self.assertEqual(request.approver_id, self.manager)
        request.action_submit()
        action = request.with_user(self.manager).action_approve()
        self._confirm_note(action, self.manager, "Kebutuhan telah diperiksa.")
        self.assertEqual(request.state, "approved")

        with Form(self.env["el.topup.request"].with_user(self.manager)) as form:
            form.name = "Pengajuan Manajer melalui formulir"
            form.approval_type_id = stock
            form.amount = 250000
            form.approver_id = self.owner
            form.description = "Kebutuhan operasional."
            form.reason = "Memerlukan keputusan Owner."
        request = form.record
        self.assertEqual(request.approver_id, self.owner)
        request.action_submit()
        self.assertEqual(request.required_role, "owner")

    def test_substitute_activation_updates_decisions_and_monitoring(self):
        substitute = new_test_user(
            self.env, login="i7_substitute", groups="el_topup_ops.group_manager",
        )
        request = self._request()
        request.substitute_approver_id = substitute
        request.action_submit()
        with self.assertRaises(AccessError):
            request.with_user(substitute).action_approve()
        action = request.with_user(self.owner).action_activate_substitute()
        self._confirm_note(action, self.owner, "Manajer utama sedang berhalangan.")
        self.assertEqual(request.active_approver_id, substitute)
        with self.assertRaises(AccessError):
            request.with_user(self.manager).action_approve()
        request.flush_recordset()
        work = self.env["el.topup.work"].with_user(self.manager).search([
            ("case_type", "=", "request"), ("source_id", "=", request.id),
        ])
        self.assertEqual(work.assignee_id, substitute)
        action = request.with_user(substitute).action_approve()
        self._confirm_note(action, substitute, "Kebutuhan telah diperiksa.")
        self.assertEqual(request.decision_by, substitute)
        with self.assertRaises(AccessError):
            request.with_user(self.owner).action_activate_substitute()

    def test_linked_escalation_decision_and_repeat_history(self):
        order = self._order()
        ticket = self._ticket(order)
        ticket.action_start()
        self._confirm_note(ticket.action_escalate(), self.cs, "Mohon jadwal pengganti.")
        request = ticket.escalation_request_id
        self.assertEqual(request.source_ticket_id, ticket)
        self.assertEqual(request.order_id, order)
        self.assertEqual(request.state, "submitted")
        self.assertEqual(request.required_role, "manager")
        self.assertFalse(self._request().with_user(self.cs).search([
            ("source_ticket_id", "=", False),
        ]))
        action = request.with_user(self.manager).action_reject()
        self._confirm_note(action, self.manager, "Jadwal tersebut belum tersedia.")
        self.assertEqual(ticket.state, "handling")
        self.assertEqual(ticket.guidance, "Jadwal tersebut belum tersedia.")
        self._confirm_note(ticket.action_escalate(), self.cs, "Mohon slot lain.")
        self.assertEqual(len(ticket.escalation_ids), 2)
        self.assertNotEqual(ticket.escalation_request_id, request)
        self.assertEqual(request.state, "rejected")

    def test_manager_assignment_and_priority_response_deadlines(self):
        order = self._order()
        other_cs = new_test_user(self.env, login="i7_other_cs", groups="el_topup_ops.group_cs")
        order.with_user(self.manager).write({"assignee_id": self.other_itemku.id})
        self.assertEqual(order.assignee_id, self.other_itemku)
        with self.assertRaises(AccessError):
            order.with_user(self.manager).write({"product_name": "Perubahan terlarang"})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            order.quantity = 0
        ticket = self._ticket(order)
        ticket.with_user(self.manager).write({"assignee_id": other_cs.id})
        self.assertEqual(ticket.assignee_id, other_cs)
        with self.assertRaises(AccessError):
            ticket.with_user(self.manager).write({"description": "Perubahan terlarang"})
        rule = self.env.ref("el_topup_ops.monitor_rule_ticket")
        ticket.priority = "3"
        self.assertEqual(ticket.response_due_at, ticket.received_at + timedelta(minutes=rule.response_minutes_urgent))
        rule.with_user(self.manager).response_minutes_urgent = 15
        self.assertEqual(ticket.response_due_at, ticket.received_at + timedelta(minutes=15))
        expected_due = ticket.response_due_at
        with self.assertRaises(UserError):
            ticket.write({"response_due_at": fields.Datetime.now() + timedelta(days=1)})
        self.assertEqual(ticket.response_due_at, expected_due)
        values = {
            "name": "Target respons tidak boleh diisi manual", "order_id": order.id,
            "category": "general", "description": "Keluhan uji.",
        }
        tickets = self.env["el.topup.ticket"].with_user(self.cs)
        with self.assertRaises(UserError):
            tickets.create(dict(values, response_due_at=expected_due))
        with self.assertRaises(UserError):
            tickets.with_context(default_response_due_at=expected_due).create(values)
        ticket.action_start()
        self.assertTrue(ticket.first_response_at)

    def test_tracking_cannot_be_disabled_by_context(self):
        order = self._order()
        ticket = self._ticket(order)
        request = self._request()
        self.env.flush_all()
        self.cr.flush()

        def assert_tracked(record, field_name, before):
            self.env.flush_all()
            self.cr.flush()
            messages = record.sudo().message_ids - before
            tracking = messages.tracking_value_ids.filtered(lambda value: value.field_id.name == field_name)
            self.assertTrue(tracking, (record._name, field_name))
            self.assertEqual(tracking.mail_message_id.author_id, record.env.user.partner_id)

        for record, field_name, action in (
            (order, "obstacle", "action_start"),
            (ticket, "progress", "action_start"),
            (request, "reason", "action_submit"),
        ):
            for flag in ("tracking_disable", "mail_notrack"):
                before = record.sudo().message_ids
                record.with_context(**{flag: True}).write({field_name: f"Catatan uji {flag}"})
                assert_tracked(record, field_name, before)
            before = record.sudo().message_ids
            getattr(record.with_context(tracking_disable=True, mail_notrack=True), action)()
            assert_tracked(record, "state", before)

    def test_legacy_ticket_keeps_guidance_flow(self):
        ticket = self._ticket(self._order())
        ticket._update_ticket(state="manager", escalation_note="Permintaan dari versi sebelumnya.")
        self.assertFalse(ticket.escalation_request_id)
        action = ticket.with_user(self.manager).action_guide()
        self._confirm_note(action, self.manager, "Lanjutkan tindak lanjut.")
        self.assertEqual(ticket.state, "handling")
        self.assertEqual(ticket.guidance_by, self.manager)
