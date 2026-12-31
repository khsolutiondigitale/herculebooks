from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.tenancy_mandates.accounting_ledger import EcritureBloqueeError
from app.modules.tenancy_mandates.fiscal_contract import (
    NaturePersonne,
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeImposition,
    RegimeTVA,
    StatutDirigeant,
)
from app.modules.tenancy_mandates.tva_ca3_engine import MoteurTVACA3


class _CurseurFake:
    def __init__(self, rows=None, one=None):
        self._rows = rows or []
        self._one = one

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._one


class _ConnFake:
    def __init__(self, rows_ecritures=None, liquidation_existante=None):
        self.rows_ecritures = rows_ecritures or []
        self.liquidation_existante = liquidation_existante
        self.snapshots = []

    def execute(self, sql, params=None):
        req = " ".join(sql.split()).upper()
        if "FROM ECRITURES_COMPTABLES" in req:
            return _CurseurFake(rows=self.rows_ecritures)
        if "FROM CALCULS_FISCAUX_SNAPSHOTS" in req:
            return _CurseurFake(one=self.liquidation_existante)
        if "INSERT INTO CALCULS_FISCAUX_SNAPSHOTS" in req:
            self.snapshots.append(params)
            return _CurseurFake()
        return _CurseurFake()


class _MoteurComptaFake:
    def __init__(self):
        self.appels = []

    def creer_ecriture(self, **kwargs):
        self.appels.append(kwargs)
        somme_d = sum((l.debit for l in kwargs["lignes"]), Decimal("0.00"))
        somme_c = sum((l.credit for l in kwargs["lignes"]), Decimal("0.00"))
        assert somme_d == somme_c
        return type("Ec", (), {"id": uuid4()})()


def test_ca3_franchise_base_retourne_zero():
    profil = ProfilEntiteFiscal(
        organization_id=uuid4(),
        nature_personne=NaturePersonne.PHYSIQUE,
        forme_juridique="EI",
        statut_dirigeant=StatutDirigeant.MICRO,
        assujetti_tva=False,
        regime_tva=RegimeTVA.FRANCHISE_BASE,
        periodicite_tva=PeriodiciteDeclarative.ANNUEL,
        regime_imposition=RegimeImposition.MICRO,
        periodicite_impot=PeriodiciteDeclarative.TRIMESTRIEL,
        periodicite_social=PeriodiciteDeclarative.MENSUEL,
    )
    moteur = MoteurTVACA3(conn=_ConnFake(), moteur_compta=_MoteurComptaFake())
    res = moteur.calculer_ca3(profil=profil, periode="2026-12")
    assert res.assujetti_tva is False
    assert res.tva_nette_a_payer == Decimal("0.00")


def test_liquidation_ca3_et_blocage_doublon():
    org_id = uuid4()
    profil = ProfilEntiteFiscal(
        organization_id=org_id,
        nature_personne=NaturePersonne.MORALE,
        forme_juridique="SASU",
        statut_dirigeant=StatutDirigeant.ASSIMILE_SALARIE,
        assujetti_tva=True,
        regime_tva=RegimeTVA.REEL_NORMAL,
        periodicite_tva=PeriodiciteDeclarative.MENSUEL,
        regime_imposition=RegimeImposition.IS,
        periodicite_impot=PeriodiciteDeclarative.TRIMESTRIEL,
        periodicite_social=PeriodiciteDeclarative.MENSUEL,
    )
    ec_id = uuid4()
    conn = _ConnFake(
        rows_ecritures=[
            (ec_id, "445710", Decimal("0.00"), Decimal("200.00")),
            (ec_id, "445660", Decimal("80.00"), Decimal("0.00")),
        ]
    )
    moteur_compta = _MoteurComptaFake()
    moteur = MoteurTVACA3(conn=conn, moteur_compta=moteur_compta)

    res = moteur.generer_od_liquidation(
        profil=profil,
        periode="2026-12",
        acteur_id=uuid4(),
        date_ecriture=date(2026, 12, 26),
    )
    assert res.tva_nette_a_payer == Decimal("120.00")
    assert res.ecriture_liquidation_id is not None
    assert len(moteur_compta.appels) == 1

    conn.liquidation_existante = (res.ecriture_liquidation_id,)
    with pytest.raises(EcritureBloqueeError):
        moteur.generer_od_liquidation(
            profil=profil,
            periode="2026-12",
            acteur_id=uuid4(),
            date_ecriture=date(2026, 12, 26),
        )

def test_ca3_detail_par_taux_et_liquidation_ventilee():
    profil = ProfilEntiteFiscal(
        organization_id=uuid4(), nature_personne=NaturePersonne.MORALE,
        forme_juridique="SASU", statut_dirigeant=StatutDirigeant.ASSIMILE_SALARIE,
        assujetti_tva=True, regime_tva=RegimeTVA.REEL_NORMAL,
        periodicite_tva=PeriodiciteDeclarative.MENSUEL,
        regime_imposition=RegimeImposition.IS,
        periodicite_impot=PeriodiciteDeclarative.TRIMESTRIEL,
        periodicite_social=PeriodiciteDeclarative.MENSUEL)
    ec = uuid4()
    conn = _ConnFake(rows_ecritures=[
        (ec, "44571200", Decimal("0.00"), Decimal("200.00")),
        (ec, "44571055", Decimal("0.00"), Decimal("11.00")),
        (ec, "44566200", Decimal("80.00"), Decimal("0.00")),
        (ec, "44566055", Decimal("5.50"), Decimal("0.00")),
    ])
    compta = _MoteurComptaFake()
    moteur = MoteurTVACA3(conn=conn, moteur_compta=compta)
    res = moteur.generer_od_liquidation(
        profil=profil, periode="2026-12", acteur_id=uuid4(),
        date_ecriture=date(2026, 12, 26))
    assert res.tva_collectee == Decimal("211.00")
    assert res.tva_deductible_abs == Decimal("85.50")
    assert res.tva_nette_a_payer == Decimal("125.50")
    detail = {d["taux"]: d for d in res.detail_par_taux}
    assert detail["20.00"]["base_ht_collectee"] == "1000.00"
    assert detail["5.50"]["base_ht_collectee"] == "200.00"
    assert detail["5.50"]["tva_deductible_abs"] == "5.50"
    comptes_soldes = {l.compte_pcg for l in compta.appels[0]["lignes"]}
    assert {"44571200", "44571055", "44566200", "44566055", "445510"} <= comptes_soldes
