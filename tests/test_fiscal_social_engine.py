from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.modules.tenancy_mandates.fiscal_contract import (
    BaremeReglementaire,
    DomaineReglementaire,
    NaturePersonne,
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeImposition,
    RegimeTVA,
    StatutDirigeant,
)
from app.modules.tenancy_mandates.fiscal_social_engine import MoteurFiscalSocial


class _FauxMoteurCompta:
    def __init__(self):
        self.appels = []

    def creer_ecriture(self, **kwargs):
        self.appels.append(kwargs)
        somme_d = sum((l.debit for l in kwargs["lignes"]), Decimal("0.00"))
        somme_c = sum((l.credit for l in kwargs["lignes"]), Decimal("0.00"))
        assert somme_d == somme_c, f"Écriture déséquilibrée: {somme_d} != {somme_c}"
        return type("Ec", (), {"id": uuid4()})()


class _FauxConn:
    def __init__(self):
        self.snapshots = []

    def execute(self, *args, **kwargs):
        self.snapshots.append((args, kwargs))
        return self


def _baremes_2026():
    d0 = date(2026, 1, 1)
    return [
        BaremeReglementaire(
            id=uuid4(),
            code_regle="SOCIAL_COTISATIONS",
            domaine=DomaineReglementaire.SOCIAL,
            version="2026.1",
            date_effet=d0,
            regle_json={
                "taux_salarial": "0.22",
                "taux_patronal": "0.42",
                "taux_pas_defaut": "0.05",
                "taux_tns": "0.45",
            },
        ),
        BaremeReglementaire(
            id=uuid4(),
            code_regle="IS_BAREME",
            domaine=DomaineReglementaire.IS,
            version="2026.1",
            date_effet=d0,
            regle_json={
                "seuil_taux_reduit": "42500",
                "taux_reduit": "0.15",
                "taux_normal": "0.25",
                "plafond_ca_pme": "10000000",
                "taux_prelevement_distributions": "0.30",
            },
        ),
        BaremeReglementaire(
            id=uuid4(),
            code_regle="IR_BAREME",
            domaine=DomaineReglementaire.IR,
            version="2026.1",
            date_effet=d0,
            regle_json={
                "abattement_micro_bic": "0.50",
                "taux_ir_forfaitaire": "0.12",
                "taux_effectif_estime": "0.20",
            },
        ),
        BaremeReglementaire(
            id=uuid4(),
            code_regle="AIDES_ALTERNANCE",
            domaine=DomaineReglementaire.ALTERNANCE,
            version="2026.1",
            date_effet=d0,
            regle_json={
                "aide_alternant_mensuelle": "500",
                "taux_exo_patronal_alternance": "0.50",
                "aide_embauche_periode": "0",
            },
        ),
    ]


def test_bilan_sasu_avec_alternant_et_is_equilibre():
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
        ca_annuel_ht=Decimal("300000.00"),
        masse_salariale_annuelle=Decimal("120000.00"),
        effectif_etp=Decimal("2.00"),
        nb_alternants=1,
        dispositifs_actifs=("EXONERATION_ALTERNANCE",),
    )
    moteur_compta = _FauxMoteurCompta()
    conn = _FauxConn()
    moteur = MoteurFiscalSocial(conn=conn, moteur_compta=moteur_compta)

    bilan = moteur.generer_ecritures_et_snapshot(
        profil=profil,
        baremes=_baremes_2026(),
        periode="2026-12",
        date_reference=date(2026, 12, 26),
        acteur_id=uuid4(),
        resultat_comptable_annuel_estime=Decimal("60000.00"),
    )

    assert bilan.masse_salariale_periode == Decimal("10000.00")
    assert bilan.aides_et_exonerations_sociales > Decimal("0.00")
    assert bilan.impot_periode > Decimal("0.00")
    assert len(moteur_compta.appels) == 2
    assert len(conn.snapshots) == 1
