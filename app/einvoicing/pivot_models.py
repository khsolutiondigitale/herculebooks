from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any


class InvoiceDirection(str, Enum):
    """Sens de la facture aligné sur 004_multi_tenant_core.sql."""

    OUTBOUND = "OUTBOUND"
    INBOUND = "INBOUND"


class InvoiceFlowType(str, Enum):
    """Type de flux réglementaire."""

    E_INVOICING = "E_INVOICING"
    E_REPORTING = "E_REPORTING"


class InvoiceTypeCode(str, Enum):
    """Codes document EN 16931 usuels (BT-3)."""

    INVOICE = "380"
    CREDIT_NOTE = "381"


EN16931_TAX_CATEGORIES: frozenset[str] = frozenset(
    {"S", "Z", "E", "AE", "K", "G", "O"}
)


@dataclass(frozen=True)
class InvoiceLinePivot:
    """Ligne pivot alignée EN 16931 + double plan comptable (pivot / local)."""

    bt_126_line_id: str
    bt_153_item_name: str
    bt_129_quantity: Decimal
    bt_146_unit_price: Decimal
    bt_131_line_net: Decimal
    en16931_tax_cat: str
    local_tax_code: str
    tax_rate: Decimal
    pivot_account_code: str
    local_account_code: str
    analytical_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "bt_126_line_id": self.bt_126_line_id,
            "bt_153_item_name": self.bt_153_item_name,
            "bt_129_quantity": str(self.bt_129_quantity),
            "bt_146_unit_price": str(self.bt_146_unit_price),
            "bt_131_line_net": str(self.bt_131_line_net),
            "en16931_tax_cat": self.en16931_tax_cat,
            "local_tax_code": self.local_tax_code,
            "tax_rate": str(self.tax_rate),
            "pivot_account_code": self.pivot_account_code,
            "local_account_code": self.local_account_code,
            "analytical_code": self.analytical_code,
        }


@dataclass(frozen=True)
class InvoicePivot:
    """Modèle pivot de facture aligné sur EN 16931 (BT-xxx) et gouvernance."""

    organization_id: str
    direction: InvoiceDirection
    flow_type: InvoiceFlowType
    bt_1_invoice_number: str
    bt_2_issue_date: date
    bt_3_type_code: str
    bt_110_net_total: Decimal
    bt_112_tax_total: Decimal
    bt_115_gross_total: Decimal
    source_file_hash: str
    review_status: str = "BROUILLON_IA"
    bt_5_currency_code: str = "EUR"
    establishment_id: str | None = None
    source_label_raw: str | None = None
    seller_identifier: str | None = None
    buyer_identifier: str | None = None
    seller_vat_id: str | None = None
    buyer_vat_id: str | None = None
    payment_due_date: date | None = None
    lines: tuple[InvoiceLinePivot, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "organization_id": self.organization_id,
            "direction": self.direction.value,
            "flow_type": self.flow_type.value,
            "bt_1_invoice_number": self.bt_1_invoice_number,
            "bt_2_issue_date": self.bt_2_issue_date.isoformat(),
            "bt_3_type_code": self.bt_3_type_code,
            "bt_5_currency_code": self.bt_5_currency_code,
            "bt_110_net_total": str(self.bt_110_net_total),
            "bt_112_tax_total": str(self.bt_112_tax_total),
            "bt_115_gross_total": str(self.bt_115_gross_total),
            "source_file_hash": self.source_file_hash,
            "source_label_raw": self.source_label_raw,
            "review_status": self.review_status,
            "seller_identifier": self.seller_identifier,
            "buyer_identifier": self.buyer_identifier,
            "seller_vat_id": self.seller_vat_id,
            "buyer_vat_id": self.buyer_vat_id,
            "payment_due_date": self.payment_due_date.isoformat() if self.payment_due_date else None,
            "lines": [line.to_dict() for line in self.lines],
        }
