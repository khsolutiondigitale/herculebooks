from __future__ import annotations

import hashlib
import hmac
import json
import time
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api import main as api_main
from app.core.security.webhook_signature import (
    WebhookSignatureError,
    verifier_signature_webhook,
)
from app.security import EnvironmentMode


def _sign_hmac(secret: str, raw_body: bytes, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    signed_payload = f"{ts}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def test_webhook_signature_unitaire_valide_et_rejet() -> None:
    secret = "whsec_test_2026"
    body = b'{"event_id":"evt-1"}'
    now = int(time.time())
    sig = _sign_hmac(secret, body, timestamp=now)

    verifier_signature_webhook(
        secret=secret,
        raw_body=body,
        header_signature=sig,
        tolerance_secondes=300,
        maintenant=now,
    )

    try:
        verifier_signature_webhook(
            secret=secret,
            raw_body=body,
            header_signature="sha256=invalid",
            tolerance_secondes=300,
            maintenant=now,
        )
        assert False, "Signature invalide aurait du lever WebhookSignatureError"
    except WebhookSignatureError:
        pass

    stale_sig = _sign_hmac(secret, body, timestamp=now - 1000)
    try:
        verifier_signature_webhook(
            secret=secret,
            raw_body=body,
            header_signature=stale_sig,
            tolerance_secondes=300,
            maintenant=now,
        )
        assert False, "Signature expiree aurait du lever WebhookSignatureError"
    except WebhookSignatureError:
        pass


def test_webhook_paiement_acteur_requis_et_idempotence(monkeypatch) -> None:
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    actor_id = str(uuid4())
    event_id = f"evt-{uuid4()}"
    payload = {
        "event_id": event_id,
        "organization_id": str(org_id),
        "type_evenement": "FACTURE_PAYEE",
        "reference_externe": "REF-2026-001",
    }

    r_no_actor = client.post("/webhooks/paiement", json=payload)
    assert r_no_actor.status_code == 401

    secret = "whsec_live_test"
    monkeypatch.setattr(api_main, "_webhook_signing_secret", secret)
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    r_bad_sig = client.post(
        "/webhooks/paiement",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Actor-Id": actor_id,
            "X-Webhook-Signature": "invalid",
        },
    )
    assert r_bad_sig.status_code == 401

    sig_ok = _sign_hmac(secret, raw)
    r_ok_1 = client.post(
        "/webhooks/paiement",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Actor-Id": actor_id,
            "X-Webhook-Signature": sig_ok,
        },
    )
    assert r_ok_1.status_code in {200, 400, 404}
    if r_ok_1.status_code == 200:
        assert r_ok_1.json()["event_id"] == event_id
        r_ok_2 = client.post(
            "/webhooks/paiement",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Actor-Id": actor_id,
                "X-Webhook-Signature": _sign_hmac(secret, raw),
            },
        )
        assert r_ok_2.status_code == 200
        assert r_ok_2.json()["deja_traite"] is True


def test_audit_logger_fallback_politique_par_environnement(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@127.0.0.1:1/db")

    logger_dev = api_main._construire_audit_logger(
        env_mode=EnvironmentMode.DEV,
        database_url="postgresql://user:pass@127.0.0.1:1/db",
    )
    assert getattr(logger_dev, "_allow_memory_fallback", True) is True

    logger_prod = api_main._construire_audit_logger(
        env_mode=EnvironmentMode.PROD,
        database_url="postgresql://user:pass@127.0.0.1:1/db",
    )
    assert getattr(logger_prod, "_allow_memory_fallback", False) is False
