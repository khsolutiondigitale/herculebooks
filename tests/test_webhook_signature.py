import json
import time
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api import main as api_main
from app.core.security.webhook_signature import signer_charge_webhook


def test_webhook_hmac_valide_invalide_et_expire(monkeypatch) -> None:
    secret = "test_secret_hmac_256"
    monkeypatch.setattr(api_main, "_webhook_signing_secret", secret)
    monkeypatch.setattr(api_main, "_webhook_tolerance_secondes", 300)

    client = TestClient(api_main.app)
    acteur = uuid4()
    org_id = api_main._org_demo.id

    corps = {
        "event_id": f"evt_sig_{uuid4()}",
        "organization_id": str(org_id),
        "type_evenement": "invoice.paid",
        "reference_externe": "in_sig_001",
    }
    raw_body = json.dumps(corps, separators=(",", ":")).encode("utf-8")

    # 1. Signature absente -> 401
    r_missing = client.post(
        "/webhooks/paiement",
        headers={"X-Actor-Id": str(acteur), "Content-Type": "application/json"},
        content=raw_body,
    )
    assert r_missing.status_code == 401

    # 2. Signature invalide -> 401
    r_bad = client.post(
        "/webhooks/paiement",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Webhook-Signature": f"t={int(time.time())},v1=0000",
            "Content-Type": "application/json",
        },
        content=raw_body,
    )
    assert r_bad.status_code == 401

    # 3. Timestamp expire -> 401
    sig_expired = signer_charge_webhook(
        secret=secret,
        raw_body=raw_body,
        timestamp=int(time.time()) - 900,
    )
    r_exp = client.post(
        "/webhooks/paiement",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Webhook-Signature": sig_expired,
            "Content-Type": "application/json",
        },
        content=raw_body,
    )
    assert r_exp.status_code == 401

    # 4. Signature valide -> 200
    sig_ok = signer_charge_webhook(secret=secret, raw_body=raw_body)
    r_ok = client.post(
        "/webhooks/paiement",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Webhook-Signature": sig_ok,
            "Content-Type": "application/json",
        },
        content=raw_body,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["statut_abonnement"] == "actif"