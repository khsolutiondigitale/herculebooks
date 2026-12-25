from __future__ import annotations

import hashlib
import hmac
import time


class WebhookSignatureError(ValueError):
    """Signature webhook absente, invalide ou hors fenetre temporelle."""


def signer_charge_webhook(
    *,
    secret: str,
    raw_body: bytes,
    timestamp: int | None = None,
) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    charge = f"{ts}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), charge, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def verifier_signature_webhook(
    *,
    secret: str,
    raw_body: bytes,
    header_signature: str | None,
    tolerance_secondes: int = 300,
    maintenant: int | None = None,
) -> None:
    if not secret:
        raise WebhookSignatureError("Secret de signature webhook non configure.")
    if not header_signature:
        raise WebhookSignatureError("Header X-Webhook-Signature manquant.")

    parties: dict[str, str] = {}
    for element in header_signature.split(","):
        morceau = element.strip()
        if "=" not in morceau:
            continue
        cle, valeur = morceau.split("=", 1)
        parties[cle.strip()] = valeur.strip()

    ts_raw = parties.get("t")
    sig_v1 = parties.get("v1")
    if not ts_raw or not sig_v1:
        raise WebhookSignatureError("Format X-Webhook-Signature invalide.")

    try:
        ts = int(ts_raw)
    except ValueError as exc:
        raise WebhookSignatureError("Timestamp webhook invalide.") from exc

    now = int(time.time()) if maintenant is None else maintenant
    if abs(now - ts) > tolerance_secondes:
        raise WebhookSignatureError("Signature webhook expiree ou hors fenetre.")

    charge = f"{ts}.".encode("utf-8") + raw_body
    attendu = hmac.new(secret.encode("utf-8"), charge, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(attendu, sig_v1.lower()):
        raise WebhookSignatureError("Signature HMAC-SHA256 invalide.")