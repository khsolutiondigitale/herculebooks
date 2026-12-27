from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.country_packs import (
    ScaleChecksumError,
    TaxScaleRecord,
    TaxScalesRepository,
    compute_scale_checksum,
)
from app.db import TenantContextError, tenant_db_transaction
from app.einvoicing import (
    InvoiceDirection,
    InvoiceFlowType,
    InvoiceLinePivot,
    InvoicePivot,
    validate_invoice_pivot,
)
from app.einvoicing.gateway import (
    GatewaySignatureError,
    GreyLabelGatewayAdapter,
)
from app.governance import AuditLogger, ReviewStatus, TransitionError, validate_transition
from app.security import (
    AuthContextError,
    AuthenticatedActor,
    EnvironmentMode,
    PermissionDeniedError,
    Role,
    authorize_action,
    resolve_actor_context,
)


def _make_hs256_jwt(payload: dict, secret: str) -> str:
    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    body = _b64(json.dumps(payload).encode("utf-8"))
    signing_input = f"{header}.{body}".encode("ascii")
    sig = _b64(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{body}.{sig}"


def test_tenant_transaction_rejects_invalid_uuid() -> None:
    with pytest.raises(TenantContextError):
        with tenant_db_transaction("not-a-uuid", autocommit_fallback=True):
            pass


def test_tax_scales_checksum_verification() -> None:
    payload = {"tranches": [{"min": 0, "rate": 0.15}]}
    checksum = compute_scale_checksum(payload)
    repo = TaxScalesRepository(allow_fallback_when_unconfigured=True)
    record = TaxScaleRecord(
        country_code="FR",
        scale_type="IS_BAREME",
        fiscal_year=2026,
        rule_version="2026.1",
        effective_from=date(2026, 1, 1),
        effective_to=None,
        scale_data=payload,
        checksum_sha256=checksum,
        source="TEST_FALLBACK",
    )
    repo.register_fallback_scale(record)

    org_id = str(uuid4())
    loaded = repo.get_scale(
        organization_id=org_id,
        country_code="FR",
        scale_type="IS_BAREME",
        fiscal_year=2026,
        prefer_fallback=True,
    )
    assert loaded.checksum_sha256 == checksum

    bad_record = TaxScaleRecord(
        country_code="FR",
        scale_type="IS_BAREME",
        fiscal_year=2026,
        rule_version="2026.1",
        effective_from=date(2026, 1, 1),
        effective_to=None,
        scale_data={"tranches": [{"min": 0, "rate": 0.25}]},
        checksum_sha256=checksum,
        source="TEST_FALLBACK",
    )
    repo.register_fallback_scale(bad_record)
    with pytest.raises(ScaleChecksumError):
        repo.get_scale(
            organization_id=org_id,
            country_code="FR",
            scale_type="IS_BAREME",
            fiscal_year=2026,
            prefer_fallback=True,
        )


def test_prod_blocks_x_actor_id_and_enforces_mfa() -> None:
    org_id = str(uuid4())
    with pytest.raises(AuthContextError):
        resolve_actor_context(
            {"X-Actor-Id": "user-1"},
            env_mode=EnvironmentMode.PROD,
        )

    secret = "test-secret-key-for-ci"
    token = _make_hs256_jwt(
        {
            "sub": "expert-1",
            "organization_id": org_id,
            "roles": [Role.EXPERT_COMPTABLE.value],
            "mfa_verified": False,
            "exp": time.time() + 300,
        },
        secret,
    )
    actor = resolve_actor_context(
        {"Authorization": f"Bearer {token}"},
        env_mode=EnvironmentMode.PROD,
        jwt_secret=secret,
    )
    with pytest.raises(PermissionDeniedError):
        authorize_action(actor, "invoice.validate_expert", target_organization_id=org_id)


def test_state_machine_and_audit_chain_integrity() -> None:
    org_id = str(uuid4())
    expert = AuthenticatedActor(
        actor_id="expert-1",
        organization_id=org_id,
        roles=frozenset({Role.EXPERT_COMPTABLE.value}),
        mfa_verified=True,
    )

    res = validate_transition(
        current_status=ReviewStatus.PRE_VALIDE_AUTO,
        target_status=ReviewStatus.VALIDE_EXPERT,
        actor=expert,
        target_organization_id=org_id,
    )
    assert res.new_status == ReviewStatus.VALIDE_EXPERT

    # Modification directe interdite après VALIDE_EXPERT
    with pytest.raises(TransitionError):
        validate_transition(
            current_status=ReviewStatus.VALIDE_EXPERT,
            target_status=ReviewStatus.BROUILLON_IA,
            actor=expert,
            target_organization_id=org_id,
        )

    # Contre-passation autorisée avec motif
    rev = validate_transition(
        current_status=ReviewStatus.VALIDE_EXPERT,
        target_status=ReviewStatus.CONTRE_PASSE,
        actor=expert,
        target_organization_id=org_id,
        reason="Erreur de saisie constatée",
    )
    assert rev.requires_reversal_entry is True

    logger = AuditLogger(allow_memory_fallback=True)
    e1 = logger.append(
        organization_id=org_id,
        entity_type="invoice",
        entity_id="inv-1",
        action="VALIDATED",
        actor_type="EXPERT",
        actor_id="expert-1",
        payload={"status": "VALIDE_EXPERT"},
        rule_version="2026.1",
        prefer_memory_fallback=True,
    )
    e2 = logger.append(
        organization_id=org_id,
        entity_type="invoice",
        entity_id="inv-1",
        action="REVERSED",
        actor_type="EXPERT",
        actor_id="expert-1",
        payload={"status": "CONTRE_PASSE"},
        rule_version="2026.1",
        prefer_memory_fallback=True,
    )
    assert e2.prev_entry_hash == e1.entry_hash
    assert logger.verify_memory_chain(org_id) is True


def test_en16931_validation_and_grey_label_webhook_idempotency() -> None:
    org_id = str(uuid4())
    line = InvoiceLinePivot(
        bt_126_line_id="1",
        bt_153_item_name="Prestation conseil",
        bt_129_quantity=Decimal("1.0000"),
        bt_146_unit_price=Decimal("1000.0000"),
        bt_131_line_net=Decimal("1000.00"),
        en16931_tax_cat="S",
        local_tax_code="TVA20",
        tax_rate=Decimal("20.000"),
        pivot_account_code="706",
        local_account_code="706000",
    )
    invoice = InvoicePivot(
        organization_id=org_id,
        direction=InvoiceDirection.OUTBOUND,
        flow_type=InvoiceFlowType.E_INVOICING,
        bt_1_invoice_number="FA-2026-001",
        bt_2_issue_date=date(2026, 12, 27),
        bt_3_type_code="380",
        bt_110_net_total=Decimal("1000.00"),
        bt_112_tax_total=Decimal("200.00"),
        bt_115_gross_total=Decimal("1200.00"),
        source_file_hash="a" * 64,
        buyer_identifier="FR123456789",
        lines=(line,),
    )
    validation = validate_invoice_pivot(invoice)
    assert validation.is_valid is True

    secret = "whsec_test_secret"
    adapter = GreyLabelGatewayAdapter(webhook_secret=secret)
    submission = adapter.submit_invoice(invoice)
    assert submission.accepted is True

    payload = {"invoice_number": "FA-2026-001", "status": "rejected"}
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()

    with pytest.raises(GatewaySignatureError):
        adapter.handle_webhook(
            organization_id=org_id,
            event_id="evt-1",
            event_type="invoice.rejected",
            payload=payload,
            signature="invalid",
        )

    first = adapter.handle_webhook(
        organization_id=org_id,
        event_id="evt-1",
        event_type="invoice.rejected",
        payload=payload,
        signature=sig,
    )
    assert first.status == "PROCESSED"
    assert first.target_review_status == "A_REVISER"

    duplicate = adapter.handle_webhook(
        organization_id=org_id,
        event_id="evt-1",
        event_type="invoice.rejected",
        payload=payload,
        signature=sig,
    )
    assert duplicate.status == "DUPLICATE_IGNORED"

    payment = adapter.handle_webhook(
        organization_id=org_id,
        event_id="evt-2",
        event_type="payment.reported",
        payload={"amount": "1200.00"},
        signature=hmac.new(
            secret.encode("utf-8"),
            json.dumps(
                {"amount": "1200.00"},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                default=str,
            ).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest(),
        bank_reconciled=False,
    )
    assert payment.requires_bank_reconciliation is True
