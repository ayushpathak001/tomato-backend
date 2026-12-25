import hashlib
import hmac
import json
import pathlib
import urllib.error
import urllib.request

env_val = None
env_path = pathlib.Path(".env")
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("WEBHOOK_SECRET="):
            env_val = line.split("=", 1)[1].strip().strip('"').strip("'")
            break

secret = (env_val or "whsec_aiopen_r2_test").encode("utf-8")
payload_obj = {
    "event_id": "evt_test_001",
    "order_id": 1,
    "status": "paid",
    "amount_cents": 29900,
}
raw_body = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
sig = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()

print("RAW_BODY:", raw_body.decode("utf-8"))
print("SIGNATURE:", sig)

req = urllib.request.Request(
    "http://127.0.0.1:8000/webhooks/payments",
    data=raw_body,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "X-Signature-256": sig,
    },
)

try:
    with urllib.request.urlopen(req) as r:
        print("RESPONSE:", r.status, r.read().decode("utf-8"))
except urllib.error.HTTPError as e:
    print("ERROR:", e.code, e.read().decode("utf-8"))
