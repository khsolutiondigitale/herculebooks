from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Mapping

from app.einvoicing.gateway.base import (
    EInvoicingGateway,
    GatewaySubmissionResult,
    WebhookProcessResult,
)
from app.einvoicing.pivot_models import InvoicePivot
from app.einvoicing.validators import validate_invoice_pivot


class GatewaySignatureError(PermissionError):
    """Levée lorsque la signature HMAC d'un webhook passerelle est invalide."""


def verify_hmac_signature(
    payload: Mapping[str, Any],
    signature: str | None,
    secret: str | None,
) -> bool:
    """Vérifie la signature HMAC-SHA256 d'un webhook si un secret est configuré."""
    if not secret:
        return True
    if not signature:
        return False
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    provided = signature.strip().removeprefix("sha256=")
    return hmac.compare_digest(expected, provided)


class GreyLabelGatewayAdapter(EInvoicingGateway):
    """Adaptateur Marque Grise pour e-invoicing / e-reporting et webhooks idempotents."""

    def __init__(
        self,
        *,
        provider_name: str = "grey_label_partner",
        webhook_secret: str | None = None,
        seen_events: set[tuple[str, str]] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.webhook_secret = webhook_secret
        self._seen_events: set[tuple[str, str]] = set(seen_events or ())

    def submit_invoice(self, invoice: InvoicePivot) -> GatewaySubmissionResult:
        validation = validate_invoice_pivot(invoice, strict=False)
        if not validation.is_valid:
            reasons = "; ".join(i.message for i in validation.blocking_issues)
            return GatewaySubmissionResult(
                accepted=False,
                gateway_provider=self.provider_name,
                gateway_status="REJECTED_VALIDATION",
                reason=reasons,
            )

        external_id = f"{self.provider_name}:{invoice.flow_type.value}:{invoice.bt_1_invoice_number}"
        return GatewaySubmissionResult(
            accepted=True,
            gateway_provider=self.provider_name,
            gateway_status="SUBMITTED",
            external_doc_id=external_id,
        )

    def check_directory(self, *, country_code: str, identifier: str) -> bool:
        return bool(country_code.strip() and identifier.strip())

    def handle_webhook(
        self,
        *,
        organization_id: str,
        event_id: str,
        event_type: str,
        payload: Mapping[str, Any],
        signature: str | None = None,
        bank_reconciled: bool = False,
    ) -> WebhookProcessResult:
        if not verify_hmac_signature(payload, signature, self.webhook_secret):
            raise GatewaySignatureError("Signature HMAC du webhook invalide.")

        dedup_key = (str(organization_id).strip(), str(event_id).strip())
        if dedup_key in self._seen_events:
            return WebhookProcessResult(
                event_id=event_id,
                event_type=event_type,
                status="DUPLICATE_IGNORED",
                detail="Événement déjà traité pour cette organisation.",
            )

        self._seen_events.add(dedup_key)
        normalized_event = event_type.strip().lower()

        # Jamais de passage automatique en VALIDE_EXPERT via webhook
        if normalized_event == "invoice.rejected":
            return WebhookProcessResult(
                event_id=event_id,
                event_type=event_type,
                status="PROCESSED",
                target_review_status="A_REVISER",
                detail="Rejet passerelle : renvoi en révision obligatoire.",
            )

        if normalized_event == "payment.reported":
            return WebhookProcessResult(
                event_id=event_id,
                event_type=event_type,
                status="PROCESSED",
                target_review_status=None,
                requires_bank_reconciliation=not bank_reconciled,
                detail=(
                    "Paiement signalé : clôture TVA sur encaissements autorisée."
                    if bank_reconciled
                    else "Paiement signalé : rapprochement bancaire requis avant clôture TVA."
                ),
            )

        return WebhookProcessResult(
            event_id=event_id,
            event_type=event_type,
            status="PROCESSED",
            target_review_status=None,
            detail="Événement passerelle journalisé.",
        )
