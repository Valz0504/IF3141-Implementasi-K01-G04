"""Run through odoo shell with dump/ mounted at /mnt/eltopup-setup."""
import base64
import json
import os
import secrets
from pathlib import Path

from odoo import fields


def setup_local(env):
    output = Path("/mnt/eltopup-setup")
    if not output.is_dir():
        raise RuntimeError("Mount folder dump ke /mnt/eltopup-setup sebelum menjalankan penyiapan.")
    users = env["res.users"].with_context(no_reset_password=True, mail_create_nosubscribe=True)
    model_data = env["ir.model.data"]

    def owned_record(key, model, values):
        xmlid = f"el_topup_local.{key}"
        record = env.ref(xmlid, raise_if_not_found=False)
        if record:
            return record
        record = model.create(values)
        model_data.create({
            "module": "el_topup_local", "name": key, "model": record._name,
            "res_id": record.id, "noupdate": True,
        })
        return record

    accounts = {}
    tokens = {}
    for key, title, role in (
        ("itemku", "Admin Itemku", "itemku"),
        ("itemku2", "Admin Itemku Kedua", "itemku"),
        ("cs", "Admin Customer Service", "cs"),
        ("manajer", "Manajer Operasional", "manager"),
        ("manajer2", "Manajer Pengganti", "manager"),
        ("owner", "Owner", "owner"),
        ("owner2", "Owner Pengganti", "owner"),
    ):
        login = f"{key}@eltopup.test"
        existing = env.ref(f"el_topup_local.user_{key}", raise_if_not_found=False)
        if not existing and users.search_count([("login", "=", login)]):
            raise RuntimeError(f"Login {login} sudah digunakan akun lain. Akun tersebut dipertahankan.")
        groups = env.ref(f"el_topup_ops.group_{role}")
        if role == "owner":
            groups |= env.ref("base.group_erp_manager")
        home = "orders" if role == "itemku" else "tickets" if role == "cs" else "work"
        user = owned_record(f"user_{key}", users, {
            "name": title, "login": login, "email": login, "password": "EltopupUji2026!",
            "groups_id": [(6, 0, groups.ids)], "tz": "Asia/Jakarta", "notification_type": "inbox",
            "action_id": env.ref(f"el_topup_ops.action_{home}").id,
        })
        if not user.action_id:
            user.action_id = env.ref(f"el_topup_ops.action_{home}").id
        accounts[key] = user
        if role in ("manager", "owner"):
            if not user.totp_enabled:
                user.totp_secret = base64.b32encode(secrets.token_bytes(20)).decode()
            tokens[login] = user.totp_secret

    for xmlid, primary, substitute in (
        ("approval_type_stock", "manajer", "manajer2"),
        ("approval_type_operations", "owner", "owner2"),
        ("approval_type_escalation_special", "manajer", "manajer2"),
        ("approval_type_escalation_urgent", "owner", "owner2"),
    ):
        rule = env.ref(f"el_topup_ops.{xmlid}")
        # Existing company choices are retained when local setup is run again.
        if not rule.primary_approver_id:
            rule.write({
                "primary_approver_id": accounts[primary].id,
                "substitute_approver_id": accounts[substitute].id,
            })

    order = owned_record("order_item", env["el.topup.order"].with_user(accounts["itemku"]), {
        "transaction_ref": "IK-UJI-001", "product_type": "item", "product_name": "Ride Potion",
        "quantity": 1, "buyer": "LoremIpsum01", "itemku_at": fields.Datetime.now(),
    })
    owned_record("order_robux", env["el.topup.order"].with_user(accounts["itemku"]), {
        "transaction_ref": "IK-UJI-002", "product_type": "robux", "product_name": "1.700 Robux",
        "quantity": 1, "buyer": "LoremIpsum02", "itemku_at": fields.Datetime.now(),
    })
    owned_record("ticket_special", env["el.topup.ticket"].with_user(accounts["cs"]), {
        "name": "Lorem ipsum dolor sit amet", "order_id": order.id,
        "category": "special", "priority": "2", "description": "Lorem ipsum dolor sit amet.",
    })
    owned_record("request_stock", env["el.topup.request"].with_user(accounts["itemku"]), {
        "name": "Lorem ipsum pengadaan stok",
        "approval_type_id": env.ref("el_topup_ops.approval_type_stock").id,
        "order_id": order.id, "description": "Lorem ipsum dolor sit amet.",
        "reason": "Lorem ipsum consectetur adipiscing elit.", "amount": 350000,
        "approver_id": accounts["manajer"].id, "substitute_approver_id": accounts["manajer2"].id,
    })
    path = output / "el_topup_2fa.json"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        json.dump(tokens, handle, indent=2)
    env.cr.commit()
    print("Akun dan data uji El Topup siap. Kode 2FA tersedia melalui scripts/totp_code.py.")


setup_local(env)
