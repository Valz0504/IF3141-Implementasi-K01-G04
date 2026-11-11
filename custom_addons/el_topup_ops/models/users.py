from odoo import Command, api, fields, models


ROLES = [
    ("itemku", "Admin Itemku"),
    ("cs", "Admin Customer Service"),
    ("manager", "Manajer Operasional"),
    ("owner", "Owner"),
]


class ResUsers(models.Model):
    _inherit = "res.users"

    el_topup_role = fields.Selection(
        ROLES, string="Peran El Topup",
        compute="_compute_el_topup_role", inverse="_inverse_el_topup_role",
        groups="base.group_erp_manager",
    )

    @api.depends("groups_id")
    def _compute_el_topup_role(self):
        groups = {role: self.env.ref(f"el_topup_ops.group_{role}") for role, _label in ROLES}
        for user in self:
            selected = [role for role, group in groups.items() if group in user.groups_id]
            user.el_topup_role = selected[0] if len(selected) == 1 else False

    def _inverse_el_topup_role(self):
        groups = {role: self.env.ref(f"el_topup_ops.group_{role}") for role, _label in ROLES}
        for user in self:
            selected = groups.get(user.el_topup_role, self.env["res.groups"])
            commands = [
                Command.unlink(group.id) for group in groups.values()
                if group in user.groups_id and group != selected
            ]
            if selected and selected not in user.groups_id:
                commands.append(Command.link(selected.id))
            if commands:
                user.write({"groups_id": commands})
