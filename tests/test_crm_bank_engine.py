from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.modules.tenancy_mandates.crm_bank_engine import (
    DocumentCommercialCandidat,
    MoteurCRMBanqueIA,
    MouvementBancaireCandidat,
)


class _ConnFake:
    def __init__(self):
        self.updates = []

    def execute(self, sql, params=None):
        self.updates.append((" ".join(sql.split()), params))
        return self


class _MoteurComptaFake:
    def __init__(self):
        self.appels = []

    def creer_ecriture(self, **kwargs):
        self.appels.append(kwargs)
        somme_d = sum((l.debit for l in kwargs["lignes"]), Decimal("0.00"))
        somme_c = sum((l.credit for l in kwargs["lignes"]), Decimal("0.00"))
        assert somme_d == somme_c
        return type("Ec", (), {"id": uuid4()})()


def test_rapprochement_auto_facture_client():
    org_id = uuid4()
    doc = DocumentCommercialCandidat(
        id=uuid4(),
        tiers_id=uuid4(),
        type_document="FACTURE",
        numero_document="FAC-2026-0042",
        montant_ttc=Decimal("1200.00"),
        date_emission=date(2026, 12, 1),
        compte_tiers_pcg="411000",
        raison_sociale="GARAGE NORD",
        statut="COMPTABILISE",
    )
    mvt = MouvementBancaireCandidat(
        id=uuid4(),
        reference_externe="VIR-998877",
        date_operation=date(2026, 12, 10),
        libelle_banque="VIR GARAGE NORD FAC-2026-0042",
        montant=Decimal("1200.00"),
        sens="CREDIT",
    )

    conn = _ConnFake()
    compta = _MoteurComptaFake()
    moteur = MoteurCRMBanqueIA(conn=conn, moteur_compta=compta)

    res = moteur.rapprocher_mouvement(
        organization_id=org_id,
        acteur_id=uuid4(),
        periode_reglement="2026-12",
        mouvement=mvt,
        candidats=[doc],
    )

    assert res.statut_rapprochement == "RAPPROCHE_AUTO_IA"
    assert res.document_commercial_id == doc.id
    assert res.ecriture_reglement_id is not None
    assert len(compta.appels) == 1
    assert compta.appels[0]["journal_code"] == "BQ"


def test_rapprochement_sens_incompatible_marque_ecart():
    org_id = uuid4()
    doc = DocumentCommercialCandidat(
        id=uuid4(),
        tiers_id=uuid4(),
        type_document="FACTURE",
        numero_document="FAC-2026-0043",
        montant_ttc=Decimal("500.00"),
        date_emission=date(2026, 12, 1),
        compte_tiers_pcg="411000",
        raison_sociale="CLIENT TEST",
        statut="EMIS",
    )
    mvt = MouvementBancaireCandidat(
        id=uuid4(),
        reference_externe="PRLV-1122",
        date_operation=date(2026, 12, 5),
        libelle_banque="PRLV CLIENT TEST",
        montant=Decimal("500.00"),
        sens="DEBIT",
    )

    conn = _ConnFake()
    compta = _MoteurComptaFake()
    moteur = MoteurCRMBanqueIA(conn=conn, moteur_compta=compta)

    res = moteur.rapprocher_mouvement(
        organization_id=org_id,
        acteur_id=uuid4(),
        periode_reglement="2026-12",
        mouvement=mvt,
        candidats=[doc],
    )

    assert res.statut_rapprochement == "ECART_A_VERIFIER"
    assert res.document_commercial_id is None
    assert res.ecriture_reglement_id is None
    assert len(compta.appels) == 0


def test_verifier_fusible_cabinet_periode_et_mandat():
    import pytest
    from uuid import uuid4
    from app.modules.tenancy_mandates.crm_bank_engine import MoteurCRMBanqueIA

    org_id = uuid4()

    class _ConnPeriodeClose:
        def execute(self, sql, params=None):
            class _Cur:
                def fetchone(self):
                    return ("CLOTUREE",) if "periodes_comptables" in sql else None
            return _Cur()

    moteur_clos = MoteurCRMBanqueIA(conn=_ConnPeriodeClose(), moteur_compta=_MoteurComptaFake())
    with pytest.raises(ValueError):
        moteur_clos.verifier_fusible_cabinet(
            organization_id=org_id,
            periode_reglement="2026-12",
        )

    class _ConnSansMandat:
        def execute(self, sql, params=None):
            class _Cur:
                def fetchone(self):
                    return None
            return _Cur()

    moteur_sans_mandat = MoteurCRMBanqueIA(conn=_ConnSansMandat(), moteur_compta=_MoteurComptaFake())
    with pytest.raises(PermissionError):
        moteur_sans_mandat.verifier_fusible_cabinet(
            organization_id=org_id,
            exiger_visa_cabinet=True,
        )
