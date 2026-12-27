from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping

from app.einvoicing.pivot_models import InvoicePivot


@dataclass(frozen=True)
class GatewaySubmissionResult:
    """Résultat d'envoi d'une facture pivot vers la passerelle."""

    accepted: bool
    gateway_provider: str
    gateway_status: str
    external_doc_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class WebhookProcessResult:
    """Résultat du traitement idempotent d'un webhook passerelle."""

    event_id: str
    event_type: str
    status: str  # PROCESSED | DUPLICATE_IGNORED | FAILED
    target_review_status: str | None = None
    requires_bank_reconciliation: bool = False
    detail: str | None = None


class EInvoicingGateway(ABC):
    """Contrat abstrait de passerelle e-invoicing / e-reporting."""

    @abstractmethod
    def submit_invoice(self, invoice: InvoicePivot) -> GatewaySubmissionResult:
        """Soumet une facture pivot après validation bloquante EN 16931."""

    @abstractmethod
    def check_directory(self, *, country_code: str, identifier: str) -> bool:
        """Vérifie la présence d'un destinataire dans l'annuaire (ex. Peppol / annuaire FR)."""

    @abstractmethod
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
        """Traite un événement webhook de façon idempotente."""
