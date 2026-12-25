import json
from uuid import uuid4

from app.core.audit.storage import AuditFileStore
from app.modules.tenancy_mandates.domain import (
    InitiateurMandat,
    JournalAuditAppendOnly,
    NiveauAccesMandat,
)
from app.modules.tenancy_mandates.service import TenancyMandateService


def test_audit_file_store_ajoute_en_append_only(tmp_path) -> None:
    journal = JournalAuditAppendOnly()
    service = TenancyMandateService(audit=journal)
    acteur = uuid4()

    cabinet = service.creer_cabinet(nom="Cabinet Alpha", siren="123456789", acteur_id=acteur)
    org = service.creer_organisation(
        siret="12345678900011",
        raison_sociale="Client SAS",
        acteur_id=acteur,
    )
    mandat = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    service.activer_mandat(mandat_id=mandat.id, acteur_id=acteur)

    fichier_audit = tmp_path / "audit.jsonl"
    store = AuditFileStore(fichier=fichier_audit)

    for entree in journal._entrees:
        store.ajouter(entree)

    lignes = fichier_audit.read_text(encoding="utf-8").splitlines()
    assert len(lignes) == len(journal._entrees)

    premiere_ligne = json.loads(lignes[0])
    assert premiere_ligne["hash_precedent"] == "GENESIS"
    assert premiere_ligne["hash_chainage"] == journal._entrees[0].hash_chainage