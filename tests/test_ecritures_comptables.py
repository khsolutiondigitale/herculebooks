from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import main as api_main
from app.modules.tenancy_mandates.accounting_ledger import (
    EcritureBloqueeError,
    LigneEcritureInput,
    verifier_equilibre_lignes,
)


def test_equilibre_partie_double_et_rejets() -> None:
    lignes_ok = [
        LigneEcritureInput(compte_pcg="411000", debit=Decimal("1200.00"), libelle_ligne="Client"),
        LigneEcritureInput(compte_pcg="706000", credit=Decimal("1000.00"), libelle_ligne="Prestation"),
        LigneEcritureInput(compte_pcg="445710", credit=Decimal("200.00"), libelle_ligne="TVA 20%"),
    ]
    total_d, total_c = verifier_equilibre_lignes(lignes_ok)
    assert total_d == Decimal("1200.00")
    assert total_c == Decimal("1200.00")

    lignes_desequilibrees = [
        LigneEcritureInput(compte_pcg="411000", debit=Decimal("1200.00")),
        LigneEcritureInput(compte_pcg="706000", credit=Decimal("1000.00")),
    ]
    with pytest.raises(EcritureBloqueeError):
        verifier_equilibre_lignes(lignes_desequilibrees)

    lignes_compte_invalide = [
        LigneEcritureInput(compte_pcg="ABC", debit=Decimal("100.00")),
        LigneEcritureInput(compte_pcg="706000", credit=Decimal("100.00")),
    ]
    with pytest.raises(ValueError):
        verifier_equilibre_lignes(lignes_compte_invalide)


def test_route_ecriture_rejette_sans_acteur_ou_desequilibree() -> None:
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id

    payload = {
        "journal_code": "VE",
        "periode": "2026-12",
        "date_ecriture": date(2026, 12, 25).isoformat(),
        "libelle": "Facture vente test",
        "piece_ref": "FAC-2026-001",
        "lignes": [
            {"compte_pcg": "411000", "debit": "1200.00", "credit": "0.00"},
            {"compte_pcg": "706000", "debit": "0.00", "credit": "1000.00"},
        ],
    }

    # Sans X-Actor-Id -> 401
    r_401 = client.post(f"/organisations/{org_id}/ecritures", json=payload)
    assert r_401.status_code == 401

    # Déséquilibrée -> 423
    r_423 = client.post(
        f"/organisations/{org_id}/ecritures",
        headers={"X-Actor-Id": str(uuid4())},
        json=payload,
    )
    assert r_423.status_code == 423


def test_creation_et_validation_ecriture_avec_audit(monkeypatch) -> None:
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    acteur_id = uuid4()
    ecriture_id = uuid4()
    audits: list[dict] = []

    class _FakeAudit:
        def enregistrer(self, **kwargs) -> None:
            audits.append(kwargs)

    class _FakeMoteur:
        def creer_ecriture(self, **kwargs):
            from app.modules.tenancy_mandates.accounting_ledger import EcritureComptable

            audits.append({"action": "CREER", **kwargs})
            return EcritureComptable(
                id=ecriture_id,
                organization_id=kwargs["organization_id"],
                journal_code=kwargs["journal_code"],
                periode=kwargs["periode"],
                date_ecriture=kwargs["date_ecriture"],
                libelle=kwargs["libelle"],
                piece_ref=kwargs["piece_ref"],
                statut="BROUILLARD",
                total_debit=Decimal("1200.00"),
                total_credit=Decimal("1200.00"),
                lignes=tuple(kwargs["lignes"]),
            )

        def valider_ecriture(self, **kwargs):
            from app.modules.tenancy_mandates.accounting_ledger import EcritureComptable

            audits.append({"action": "VALIDER", **kwargs})
            return EcritureComptable(
                id=kwargs["ecriture_id"],
                organization_id=kwargs["organization_id"],
                journal_code="VE",
                periode="2026-12",
                date_ecriture=date(2026, 12, 25),
                libelle="Facture vente test",
                piece_ref="FAC-2026-001",
                statut="VALIDEE",
                total_debit=Decimal("1200.00"),
                total_credit=Decimal("1200.00"),
                lignes=(),
            )

    _pile_reelle = api_main._construire_pile
    def _pile_avec_fake(conn):
        pile = _pile_reelle(conn)
        pile.moteur_compta = _FakeMoteur()
        return pile
    monkeypatch.setattr(api_main, "_construire_pile", _pile_avec_fake)

    payload = {
        "journal_code": "VE",
        "periode": "2026-12",
        "date_ecriture": "2026-12-25",
        "libelle": "Facture vente test",
        "piece_ref": "FAC-2026-001",
        "lignes": [
            {"compte_pcg": "411000", "debit": "1200.00", "credit": "0.00"},
            {"compte_pcg": "706000", "debit": "0.00", "credit": "1200.00"},
        ],
    }

    r_create = client.post(
        f"/organisations/{org_id}/ecritures",
        headers={"X-Actor-Id": str(acteur_id)},
        json=payload,
    )
    assert r_create.status_code == 201
    assert r_create.json()["statut"] == "BROUILLARD"

    r_val = client.post(
        f"/organisations/{org_id}/ecritures/{ecriture_id}/valider",
        headers={"X-Actor-Id": str(acteur_id)},
    )
    assert r_val.status_code == 200
    assert r_val.json()["statut"] == "VALIDEE"
    assert [a["action"] for a in audits] == ["CREER", "VALIDER"]


def test_ecriture_bloquee_si_dossier_gele(monkeypatch) -> None:
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id

    class _FakeMoteurBloque:
        def creer_ecriture(self, **kwargs):
            raise EcritureBloqueeError("Écriture bloquée : dossier en statut 'lecture_gel_ecriture'.")

    _pile_reelle = api_main._construire_pile
    def _pile_avec_fake(conn):
        pile = _pile_reelle(conn)
        pile.moteur_compta = _FakeMoteurBloque()
        return pile
    monkeypatch.setattr(api_main, "_construire_pile", _pile_avec_fake)

    payload = {
        "journal_code": "OD",
        "periode": "2026-12",
        "date_ecriture": "2026-12-25",
        "libelle": "Ajustement",
        "lignes": [
            {"compte_pcg": "606000", "debit": "50.00", "credit": "0.00"},
            {"compte_pcg": "401000", "debit": "0.00", "credit": "50.00"},
        ],
    }

    r = client.post(
        f"/organisations/{org_id}/ecritures",
        headers={"X-Actor-Id": str(uuid4())},
        json=payload,
    )
    assert r.status_code == 423