"""Show the current 2FA code for the dedicated local El Topup test accounts."""
import argparse
import base64
import hashlib
import hmac
import json
import struct
import time
from pathlib import Path


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("login", help="Contoh: manajer@eltopup.test")
arguments = parser.parse_args()
path = Path(__file__).resolve().parents[1] / "dump" / "el_topup_2fa.json"
if not path.exists():
    parser.error("Jalankan penyiapan akun uji sesuai README terlebih dahulu.")
tokens = json.loads(path.read_text())
if arguments.login not in tokens:
    parser.error("Akun uji tersebut tidak memakai 2FA atau belum disiapkan.")
key = base64.b32decode(tokens[arguments.login])
counter = struct.pack(">Q", int(time.time()) // 30)
digest = hmac.new(key, counter, hashlib.sha1).digest()
offset = digest[-1] & 15
code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000
print(f"{code:06d}")
