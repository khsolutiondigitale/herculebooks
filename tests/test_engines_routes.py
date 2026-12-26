from __future__ import annotations

from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient

from app.api import main as api_main


def _client() -> TestClient:
    return TestClient(api_main.app)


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
    d0 = '2026-01-01'
    return [
        {
            'id': str(uuid4()),
            'code_regle': 'SOCIAL_COTISATIONS',
            'domaine': 'SOCIAL',
            'version': '2026.1',
            'date_effet': d0,
            'date_fin': None,
            'regle_json': {
                'taux_salarial': '0.22',
                'taux_patronal': '0.42',
                'taux_pas_defaut': '0.05',
                'taux_tns': '0.45',
            },
        },
        {
            'id': str(uuid4()),
            'code_regle': 'IS_BAREME',
            'domaine': 'IS',
            'version': '2026.1',
            'date_effet': d0,
            'date_fin': None,
            'regle_json': {
                'seuil_taux_reduit': '42500',
                'taux_reduit': '0.15',
                'taux_normal': '0.25',
                'plafond_ca_pme': '10000000',
                'taux_prelevement_distributions': '0.30',
            },
        },
        {
            'id': str(uuid4()),
            'code_regle': 'IR_BAREME',
            'domaine': 'IR',
            'version': '2026.1',
            'date_effet': d0,
            'date_fin': None,
            'regle_json': {
                'abattement_micro_bic': '0.50',
                'taux_ir_forfaitaire': '0.12',
                'taux_effectif_estime': '0.20',
            },
        },
        {
            'id': str(uuid4()),
            'code_regle': 'AIDES_ALTERNANCE',
            'domaine': 'ALTERNANCE',
            'version': '2026.1',
            'date_effet': d0,
            'date_fin': None,
            'regle_json': {
                'aide_alternant_mensuelle': '500',
                'taux_exo_patronal_alternance': '0.50',
                'aide_embauche_periode': '0',
            },
        },
    ]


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
