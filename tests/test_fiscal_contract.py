from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.tenancy_mandates.fiscal_contract import (
    BaremeReglementaire,
    ContratFiscalError,
    DomaineReglementaire,
    NaturePersonne,
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeImposition,
    RegimeTVA,
    StatutDirigeant,
    selectionner_bareme_actif,
)


def test_profil_sasu_valide_et_snapshot():
    profil = ProfilEntiteFiscal(
        organization_id=uuid4(),
        nature_personne=NaturePersonne.MORALE,
        forme_juridique="SASU",
        statut_dirigeant=StatutDirigeant.ASSIMILE_SALARIE,
        assujetti_tva=True,
        regime_tva=RegimeTVA.REEL_NORMAL,
        periodicite_tva=PeriodiciteDeclarative.MENSUEL,
        regime_imposition=RegimeImposition.IS,
        periodicite_impot=PeriodiciteDeclarative.TRIMESTRIEL,
        periodicite_social=PeriodiciteDeclarative.MENSUEL,
        ca_annuel_ht=Decimal("450000.00"),
        nb_alternants=1,
        dispositifs_actifs=("AIDE_ALTERNANCE",),
    )
    snap = profil.to_snapshot()
    assert snap["forme_juridique"] == "SASU"
    assert snap["ca_annuel_ht"] == "450000.00"
    assert snap["dispositifs_actifs"] == ["AIDE_ALTERNANCE"]


def test_profil_rejette_incoherence_tva_et_statut():
    with pytest.raises(ContratFiscalError):
        ProfilEntiteFiscal(
            organization_id=uuid4(),
            nature_personne=NaturePersonne.MORALE,
            forme_juridique="SARL",
            statut_dirigeant=StatutDirigeant.TNS,
            assujetti_tva=False,
            regime_tva=RegimeTVA.REEL_NORMAL,
            periodicite_tva=PeriodiciteDeclarative.MENSUEL,
            regime_imposition=RegimeImposition.IS,
            periodicite_impot=PeriodiciteDeclarative.ANNUEL,
            periodicite_social=PeriodiciteDeclarative.TRIMESTRIEL,
        )

    with pytest.raises(ContratFiscalError):
        ProfilEntiteFiscal(
            organization_id=uuid4(),
            nature_personne=NaturePersonne.MORALE,
            forme_juridique="SAS",
            statut_dirigeant=StatutDirigeant.ASSIMILE_SALARIE,
            assujetti_tva=True,
            regime_tva=RegimeTVA.REEL_NORMAL,
            periodicite_tva=PeriodiciteDeclarative.MENSUEL,
            regime_imposition=RegimeImposition.MICRO,
            periodicite_impot=PeriodiciteDeclarative.ANNUEL,
            periodicite_social=PeriodiciteDeclarative.MENSUEL,
        )


def test_selection_bareme_par_millesime():
    b_2025 = BaremeReglementaire(
        id=uuid4(),
        code_regle="IS_TAUX_PME",
        domaine=DomaineReglementaire.IS,
        version="2025.1",
        date_effet=date(2025, 1, 1),
        date_fin=date(2025, 12, 31),
        regle_json={"seuil": 42500, "taux_reduit": 0.15, "taux_normal": 0.25},
    )
    b_2026 = BaremeReglementaire(
        id=uuid4(),
        code_regle="IS_TAUX_PME",
        domaine=DomaineReglementaire.IS,
        version="2026.1",
        date_effet=date(2026, 1, 1),
        regle_json={"seuil": 42500, "taux_reduit": 0.15, "taux_normal": 0.25},
    )

    actif_2025 = selectionner_bareme_actif(
        [b_2025, b_2026],
        code_regle="IS_TAUX_PME",
        date_reference=date(2025, 6, 15),
    )
    actif_2026 = selectionner_bareme_actif(
        [b_2025, b_2026],
        code_regle="IS_TAUX_PME",
        date_reference=date(2026, 12, 26),
    )

    assert actif_2025.version == "2025.1"
    assert actif_2026.version == "2026.1"

    with pytest.raises(ContratFiscalError):
        selectionner_bareme_actif(
            [b_2025, b_2026],
            code_regle="IS_TAUX_PME",
            date_reference=date(2024, 12, 31),
        )
