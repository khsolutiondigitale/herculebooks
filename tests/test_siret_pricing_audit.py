from decimal import Decimal
import random
from uuid import uuid4

from app.api.main import _journal_audit, _service
from app.modules.tenancy_mandates.siret_pricing import RegimeTva, StatutTarification


def test_creer_organisation_trace_abonnement_tarif_calcule() -> None:
    acteur = uuid4()
    siret_unique = f"{random.randint(100000000, 999999999)}00047"

    org = _service.creer_organisation(
        siret=siret_unique,
        raison_sociale="Client Vitrage Test",
        acteur_id=acteur,
        ca_annuel_ht=Decimal("400000"),
        nb_salaries=3,
        regime_tva=RegimeTva.AVEC_TVA,
    )

    tarif = _service.dernier_resultat_tarifaire[org.id]
    assert tarif.statut_tarif == StatutTarification.TARIF_VERROUILLE
    assert tarif.tarif_mensuel_ht == Decimal("180.00")

    entrees = _journal_audit.lister_entrees_organisation(org.id)
    assert any(e["action"] == "ABONNEMENT_TARIF_CALCULE" for e in entrees)

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None