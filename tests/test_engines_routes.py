from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import date
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import main as api_main
from app.api.engines_routes import build_engines_router
from app.governance import AuditLogger
from app.security import EnvironmentMode


def _client() -> TestClient:
    return TestClient(api_main.app)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_jwt(payload: dict[str, Any], secret: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{body}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{body}.{_b64url(sig)}"


def _profil_payload() -> dict[str, object]:
    return {
        "nature_personne": "MORALE",
        "forme_juridique": "SASU",
        "statut_dirigeant": "ASSIMILE_SALARIE",
        "assujetti_tva": True,
        "regime_tva": "REEL_NORMAL",
        "periodicite_tva": "MENSUEL",
        "regime_imposition": "IS",
        "periodicite_impot": "TRIMESTRIEL",
        "periodicite_social": "MENSUEL",
        "ca_annuel_ht": "12000.00",
        "masse_salariale_annuelle": "0.00",
        "effectif_etp": "0.00",
        "nb_alternants": 0,
        "dispositifs_actifs": [],
        "est_entite_liee_groupe": False,
    }


def _baremes_payload() -> list[dict[str, object]]:
    d0 = "2026-01-01"
    return [
        {
            "id": str(uuid4()),
            "code_regle": "SOCIAL_COTISATIONS",
            "domaine": "SOCIAL",
            "version": "2026.1",
            "date_effet": d0,
            "date_fin": None,
            "regle_json": {
                "taux_salarial": "0.22",
                "taux_patronal": "0.42",
                "taux_pas_defaut": "0.05",
                "taux_tns": "0.45",
            },
        },
        {
            "id": str(uuid4()),
            "code_regle": "IS_BAREME",
            "domaine": "IS",
            "version": "2026.1",
            "date_effet": d0,
            "date_fin": None,
            "regle_json": {
                "seuil_taux_reduit": "42500",
                "taux_reduit": "0.15",
                "taux_normal": "0.25",
                "plafond_ca_pme": "10000000",
                "taux_prelevement_distributions": "0.30",
            },
        },
        {
            "id": str(uuid4()),
            "code_regle": "IR_BAREME",
            "domaine": "IR",
            "version": "2026.1",
            "date_effet": d0,
            "date_fin": None,
            "regle_json": {
                "abattement_micro_bic": "0.50",
                "taux_ir_forfaitaire": "0.12",
                "taux_effectif_estime": "0.20",
            },
        },
        {
            "id": str(uuid4()),
            "code_regle": "AIDES_ALTERNANCE",
            "domaine": "ALTERNANCE",
            "version": "2026.1",
            "date_effet": d0,
            "date_fin": None,
            "regle_json": {
                "aide_alternant_mensuelle": "500",
                "taux_exo_patronal_alternance": "0.50",
                "aide_embauche_periode": "0",
            },
        },
    ]


def _extract_audit_entries(audit_logger: AuditLogger, org_id: str) -> list[Any]:
    chain = getattr(audit_logger, "_memory_chain", None)
    if isinstance(chain, dict):
        entries = chain.get(org_id)
        if isinstance(entries, (list, tuple)):
            return list(entries)
    for attr in ("memory_entries", "_memory_entries", "entries", "_entries", "records", "_records"):
        val = getattr(audit_logger, attr, None)
        if isinstance(val, (list, tuple)):
            return list(val)
    for method_name in ("list_entries", "get_entries", "entries_for_org"):
        fn = getattr(audit_logger, method_name, None)
        if callable(fn):
            try:
                res = fn(org_id)
                if isinstance(res, (list, tuple)):
                    return list(res)
            except TypeError:
                pass
    for val in vars(audit_logger).values():
        if isinstance(val, (list, tuple)):
            return list(val)
    return []


def test_tva_ca3_calcul_et_liquidation_garde_acteur() -> None:
    client = _client()
    org_id = api_main._org_demo.id
    body = {
        "periode": "2026-11",
        "date_ecriture": "2026-11-30",
        "bareme_version": "2026.1",
        "profil": _profil_payload(),
    }

    r_calc = client.post(f"/organisations/{org_id}/tva/ca3/calcul", json=body)
    assert r_calc.status_code == 200
    assert r_calc.json()["periode"] == "2026-11"

    r_no_actor = client.post(f"/organisations/{org_id}/tva/ca3/liquidation", json=body)
    assert r_no_actor.status_code == 400

    r_liq = client.post(
        f"/organisations/{org_id}/tva/ca3/liquidation",
        headers={"X-Actor-Id": str(uuid4())},
        json=body,
    )
    assert r_liq.status_code == 200
    assert r_liq.json()["organization_id"] == str(org_id)


def test_fiscal_social_bilan_et_ecritures() -> None:
    client = _client()
    org_id = api_main._org_demo.id
    body = {
        "periode": "2026-11",
        "date_reference": "2026-11-30",
        "profil": _profil_payload(),
        "baremes": _baremes_payload(),
        "resultat_comptable_annuel_estime": "1000.00",
        "charges_non_deductibles_annuelles": "0.00",
        "subventions_a_deduire_annuelles": "0.00",
        "dividendes_distribues_periode": "0.00",
    }

    r_bilan = client.post(f"/organisations/{org_id}/fiscal-social/bilan", json=body)
    assert r_bilan.status_code == 200

    r_no_actor = client.post(f"/organisations/{org_id}/fiscal-social/ecritures", json=body)
    assert r_no_actor.status_code == 400

    r_ecr = client.post(
        f"/organisations/{org_id}/fiscal-social/ecritures",
        headers={"X-Actor-Id": str(uuid4())},
        json=body,
    )
    assert r_ecr.status_code == 200


def test_crm_comptabiliser_et_banque_rapprocher() -> None:
    client = _client()
    org_id = api_main._org_demo.id
    doc_id = uuid4()
    actor_headers = {"X-Actor-Id": str(uuid4())}

    r_doc = client.post(
        f"/organisations/{org_id}/crm/documents/{doc_id}/comptabiliser",
        headers=actor_headers,
        json={"compte_produit_ou_charge": "706000", "compte_tva": "445710"},
    )
    assert r_doc.status_code in {404, 422}

    r_bank = client.post(
        f"/organisations/{org_id}/banque/rapprocher",
        headers=actor_headers,
        json={
            "periode_reglement": "2026-11",
            "mouvement_id": str(uuid4()),
            "reference_externe": "VIR-TEST-001",
            "date_operation": date(2026, 11, 15).isoformat(),
            "libelle_banque": "CLIENT DEMO",
            "montant": "120.00",
            "sens": "CREDIT",
            "compte_banque_pcg": "512000",
            "candidats": [],
        },
    )
    assert r_bank.status_code == 200
    assert r_bank.json()["statut_rapprochement"] in {
        "NON_RAPPROCHE",
        "ECART_A_VERIFIER",
        "A_VALIDER",
        "RAPPROCHE",
    }


def test_organisation_inconnue_404() -> None:
    client = _client()
    r = client.post(
        f"/organisations/{uuid4()}/tva/ca3/calcul",
        json={
            "periode": "2026-11",
            "date_ecriture": "2026-11-30",
            "profil": _profil_payload(),
        },
    )
    assert r.status_code == 404


def test_prod_strict_jwt_org_guard_et_audit() -> None:
    secret = "test-secret-prod-2026"
    audit_logger = AuditLogger(allow_memory_fallback=True)
    org_id = api_main._org_demo.id
    other_org_id = uuid4()

    sub_app = FastAPI()
    sub_app.include_router(
        build_engines_router(
            tenant_conn_provider=lambda org_id: api_main.pooled_tenant_transaction(org_id),
            ledger_provider=lambda conn: api_main._construire_pile(conn).moteur_compta,
            org_exists_provider=lambda oid: oid in {org_id, other_org_id},
            env_mode=EnvironmentMode.PROD,
            jwt_secret=secret,
            audit_logger=audit_logger,
        )
    )
    client = TestClient(sub_app)
    body = {
        "periode": "2026-11",
        "date_ecriture": "2026-11-30",
        "bareme_version": "2026.1",
        "profil": _profil_payload(),
    }

    r_no_jwt = client.post(f"/organisations/{org_id}/tva/ca3/liquidation", json=body)
    assert r_no_jwt.status_code == 401

    now = int(time.time())
    token_other_org = _make_jwt(
        {
            "sub": str(uuid4()),
            "org_id": str(other_org_id),
            "roles": ["EXPERT_COMPTABLE"],
            "mfa": True,
            "exp": now + 300,
        },
        secret,
    )
    r_wrong_org = client.post(
        f"/organisations/{org_id}/tva/ca3/liquidation",
        headers={"Authorization": f"Bearer {token_other_org}"},
        json=body,
    )
    assert r_wrong_org.status_code == 403

    token_viewer = _make_jwt(
        {
            "sub": str(uuid4()),
            "org_id": str(org_id),
            "roles": ["LECTEUR"],
            "mfa": True,
            "exp": now + 300,
        },
        secret,
    )
    r_role = client.post(
        f"/organisations/{org_id}/tva/ca3/liquidation",
        headers={"Authorization": f"Bearer {token_viewer}"},
        json=body,
    )
    assert r_role.status_code == 403

    token_ok = _make_jwt(
        {
            "sub": str(uuid4()),
            "org_id": str(org_id),
            "roles": ["EXPERT_COMPTABLE"],
            "mfa": True,
            "exp": now + 300,
        },
        secret,
    )
    r_ok = client.post(
        f"/organisations/{org_id}/tva/ca3/liquidation",
        headers={"Authorization": f"Bearer {token_ok}"},
        json=body,
    )
    assert r_ok.status_code == 200

    entries = _extract_audit_entries(audit_logger, str(org_id))
    assert any(
        (
            entry.get("action") == "CA3_LIQUIDATED"
            and entry.get("organization_id", str(org_id)) == str(org_id)
            if isinstance(entry, dict)
            else getattr(entry, "action", None) == "CA3_LIQUIDATED"
            and getattr(entry, "organization_id", str(org_id)) == str(org_id)
        )
        for entry in entries
    )
    assert audit_logger.verify_memory_chain(str(org_id))
