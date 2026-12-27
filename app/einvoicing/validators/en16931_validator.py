from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from app.einvoicing.pivot_models import (
    EN16931_TAX_CATEGORIES,
    InvoiceDirection,
    InvoiceFlowType,
    InvoicePivot,
)

_TOLERANCE = Decimal("0.02")


class EN16931ValidationError(ValueError):
    """Levée lorsque la validation bloquante EN 16931 échoue."""


@dataclass(frozen=True)
class ValidationIssue:
    """Anomalie détectée lors d'un contrôle EN 16931."""

    code: str
    field: str
    message: str
    blocking: bool = True


@dataclass(frozen=True)
class EN16931ValidationResult:
    """Résultat complet de validation d'une facture pivot."""

    is_valid: bool
    recommended_status: str
    issues: tuple[ValidationIssue, ...] = field(default_factory=tuple)

    @property
    def blocking_issues(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.blocking)


def _is_valid_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        UUID(str(value).strip())
        return True
    except (ValueError, TypeError):
        return False


def validate_invoice_pivot(
    invoice: InvoicePivot,
    *,
    strict: bool = False,
) -> EN16931ValidationResult:
    """
    Valide un InvoicePivot avant émission / transmission passerelle.

    - Vérifie les champs BT-xxx obligatoires et la devise ISO-4217.
    - Vérifie la cohérence BT-110 + BT-112 = BT-115 (tolérance 0,02 EUR).
    - Vérifie la cohérence des lignes et des catégories TVA EN 16931.
    - Vérifie la cohérence des identifiants selon le flux (E_INVOICING vs E_REPORTING).
    - En cas d'erreur bloquante, recommande 'A_REVISER' (jamais VALIDE_EXPERT).
    """
    issues: list[ValidationIssue] = []

    if not _is_valid_uuid(invoice.organization_id):
        issues.append(
            ValidationIssue(
                code="BR-ORG-01",
                field="organization_id",
                message="organization_id doit être un UUID valide.",
            )
        )

    if not invoice.bt_1_invoice_number or not invoice.bt_1_invoice_number.strip():
        issues.append(
            ValidationIssue(
                code="BT-1",
                field="bt_1_invoice_number",
                message="Le numéro de facture (BT-1) est obligatoire.",
            )
        )

    if invoice.bt_3_type_code not in ("380", "381"):
        issues.append(
            ValidationIssue(
                code="BT-3",
                field="bt_3_type_code",
                message="Type de document (BT-3) non supporté (attendu: 380 ou 381).",
            )
        )

    currency = (invoice.bt_5_currency_code or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        issues.append(
            ValidationIssue(
                code="BT-5",
                field="bt_5_currency_code",
                message="Devise (BT-5) invalide (code ISO-4217 sur 3 lettres requis).",
            )
        )

    if not invoice.source_file_hash or len(invoice.source_file_hash.strip()) < 16:
        issues.append(
            ValidationIssue(
                code="AUD-HASH-01",
                field="source_file_hash",
                message="L'empreinte source_file_hash est obligatoire pour la traçabilité.",
            )
        )

    expected_gross = invoice.bt_110_net_total + invoice.bt_112_tax_total
    if abs(expected_gross - invoice.bt_115_gross_total) > _TOLERANCE:
        issues.append(
            ValidationIssue(
                code="BR-CO-15",
                field="bt_115_gross_total",
                message=(
                    f"Incohérence totaux : BT-110 ({invoice.bt_110_net_total}) + "
                    f"BT-112 ({invoice.bt_112_tax_total}) != BT-115 ({invoice.bt_115_gross_total})."
                ),
            )
        )

    if invoice.flow_type == InvoiceFlowType.E_INVOICING:
        if invoice.direction == InvoiceDirection.OUTBOUND and not invoice.buyer_identifier:
            issues.append(
                ValidationIssue(
                    code="BR-BT-10",
                    field="buyer_identifier",
                    message="Identifiant acheteur requis pour un flux E_INVOICING sortant.",
                )
            )
        if invoice.direction == InvoiceDirection.INBOUND and not invoice.seller_identifier:
            issues.append(
                ValidationIssue(
                    code="BR-BT-09",
                    field="seller_identifier",
                    message="Identifiant vendeur requis pour un flux E_INVOICING entrant.",
                )
            )

    if not invoice.lines:
        issues.append(
            ValidationIssue(
                code="BR-16",
                field="lines",
                message="Au moins une ligne de facture est requise.",
            )
        )
    else:
        lines_net_sum = Decimal("0.00")
        for idx, line in enumerate(invoice.lines, start=1):
            lines_net_sum += line.bt_131_line_net
            tax_cat = (line.en16931_tax_cat or "").strip().upper()
            if tax_cat not in EN16931_TAX_CATEGORIES:
                issues.append(
                    ValidationIssue(
                        code="BR-S-01",
                        field=f"lines[{idx}].en16931_tax_cat",
                        message=f"Catégorie TVA EN 16931 invalide : {line.en16931_tax_cat}.",
                    )
                )
            if line.tax_rate < Decimal("0"):
                issues.append(
                    ValidationIssue(
                        code="BR-RATE-01",
                        field=f"lines[{idx}].tax_rate",
                        message="Le taux de TVA ne peut pas être négatif.",
                    )
                )
            if not line.pivot_account_code.strip() or not line.local_account_code.strip():
                issues.append(
                    ValidationIssue(
                        code="COA-MAP-01",
                        field=f"lines[{idx}].local_account_code",
                        message="Les comptes pivot et local sont obligatoires.",
                    )
                )

        if abs(lines_net_sum - invoice.bt_110_net_total) > _TOLERANCE:
            issues.append(
                ValidationIssue(
                    code="BR-CO-10",
                    field="bt_110_net_total",
                    message=(
                        f"Somme des lignes HT ({lines_net_sum}) != BT-110 ({invoice.bt_110_net_total})."
                    ),
                )
            )

    has_blocking = any(issue.blocking for issue in issues)
    result = EN16931ValidationResult(
        is_valid=not has_blocking,
        recommended_status="A_REVISER" if has_blocking else invoice.review_status,
        issues=tuple(issues),
    )

    if strict and has_blocking:
        raise EN16931ValidationError(
            "; ".join(issue.message for issue in result.blocking_issues)
        )

    return result
