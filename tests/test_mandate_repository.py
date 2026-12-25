from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.modules.tenancy_mandates.domain import (
    Cabinet,
    InitiateurMandat,
    JournalAuditAppendOnly,
    MandatCabinet,
    NiveauAccesMandat,
    Organisation,
)
from app.modules.tenancy_mandates.repository import InMemoryMandateRepository, MandateRepository
from app.modules.tenancy_mandates.service import TenancyMandateService


class _DepotStubNonMemoire(MandateRepository):
    def __init__(self) -> None:
        self._inner = InMemoryMandateRepository()

    def save_cabinet(self, cabinet: Cabinet) -> None:
        self._inner.save_cabinet(cabinet)

    def get_cabinet(self, cabinet_id: UUID) -> Cabinet | None:
        return self._inner.get_cabinet(cabinet_id)

    def save_organisation(self, organisation: Organisation) -> None:
        self._inner.save_organisation(organisation)

    def get_organisation(self, organization_id: UUID) -> Organisation | None:
        return self._inner.get_organisation(organization_id)

    def save_mandat(self, mandat: MandatCabinet) -> None:
        self._inner.save_mandat(mandat)

    def get_mandat(self, mandat_id: UUID) -> MandatCabinet | None:
        return self._inner.get_mandat(mandat_id)

    def list_mandats_organisation(self, organization_id: UUID) -> list[MandatCabinet]:
        return self._inner.list_mandats_organisation(organization_id)


def test_in_memory_repository_sauvegarde_et_filtre_mandats() -> None:
    repo = InMemoryMandateRepository()
    service = TenancyMandateService(audit=JournalAuditAppendOnly(), repository=repo)
    acteur = uuid4()

    cabinet = service.creer_cabinet(nom="Cabinet Alpha", siren="123456789", acteur_id=acteur)
    org_a = service.creer_organisation(
        siret="12345678900011",
        raison_sociale="Client A",
        acteur_id=acteur,
    )
    org_b = service.creer_organisation(
        siret="98765432100022",
        raison_sociale="Client B",
        acteur_id=acteur,
    )

    mandat_a = service.inviter_mandat(
        organization_id=org_a.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    service.activer_mandat(mandat_id=mandat_a.id, acteur_id=acteur)

    mandat_b = service.inviter_mandat(
        organization_id=org_b.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    service.activer_mandat(mandat_id=mandat_b.id, acteur_id=acteur)

    assert repo.get_cabinet(cabinet.id) == cabinet
    assert repo.get_organisation(org_a.id) == org_a

    mandats_a = repo.list_mandats_organisation(org_a.id)
    assert len(mandats_a) == 1
    assert mandats_a[0].id == mandat_a.id


def test_service_injection_repository_et_garde_acces_direct() -> None:
    repo = InMemoryMandateRepository()
    service = TenancyMandateService(audit=JournalAuditAppendOnly(), repository=repo)
    acteur = uuid4()

    cabinet = service.creer_cabinet(nom="Cabinet Beta", siren="555666777", acteur_id=acteur)
    org = service.creer_organisation(
        siret="55566677700011",
        raison_sociale="Client Injection",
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

    assert repo.get_cabinet(cabinet.id) == cabinet
    assert repo.get_organisation(org.id) == org
    assert [m.id for m in repo.list_mandats_organisation(org.id)] == [mandat.id]

    service_stub = TenancyMandateService(
        audit=JournalAuditAppendOnly(),
        repository=_DepotStubNonMemoire(),
    )
    with pytest.raises(AttributeError):
        _ = service_stub.cabinets