from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.modules.tenancy_mandates.domain import (
    DossierGelEcritureError,
    InitiateurMandat,
    IsolationViolationError,
    NiveauAccesMandat,
    StatutAbonnement,
)
from app.modules.tenancy_mandates.permissions import ContexteAccesTenant, GardeAccesTenant
from app.modules.tenancy_mandates.service import TenancyMandateService


@dataclass
class _AuditFake:
    entries: list[dict[str, Any]] = field(default_factory=list)

    def enregistrer(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def test_isolation_client_et_gel_ecriture() -> None:
    service = TenancyMandateService(audit=_AuditFake())
    acteur_id: UUID = uuid4()

    org_a = service.creer_organisation(
        siret="11111111100011",
        raison_sociale="Org A",
        acteur_id=acteur_id,
    )
    org_b = service.creer_organisation(
        siret="22222222200011",
        raison_sociale="Org B",
        acteur_id=acteur_id,
    )

    garde = GardeAccesTenant(service=service)
    ctx_a = ContexteAccesTenant(acteur_id=acteur_id, acteur_organization_id=org_a.id)

    garde.autoriser_lecture(contexte=ctx_a, organization_id=org_a.id)
    garde.autoriser_ecriture(contexte=ctx_a, organization_id=org_a.id)

    with pytest.raises(IsolationViolationError):
        garde.autoriser_lecture(contexte=ctx_a, organization_id=org_b.id)

    service.changer_statut_abonnement(
        organization_id=org_a.id,
        nouveau_statut=StatutAbonnement.IMPAYE_SUSPENDU,
        acteur_id=acteur_id,
    )

    garde.autoriser_lecture(contexte=ctx_a, organization_id=org_a.id)
    with pytest.raises(DossierGelEcritureError):
        garde.autoriser_ecriture(contexte=ctx_a, organization_id=org_a.id)


def test_permissions_cabinet_mandat_actif_et_lecture_seule() -> None:
    service = TenancyMandateService(audit=_AuditFake())
    acteur_id: UUID = uuid4()

    cabinet = service.creer_cabinet(nom="Cabinet Alpha", siren="987654321", acteur_id=acteur_id)
    org = service.creer_organisation(
        siret="33333333300011",
        raison_sociale="Org Alpha",
        acteur_id=acteur_id,
    )

    garde = GardeAccesTenant(service=service)
    ctx_cabinet = ContexteAccesTenant(acteur_id=acteur_id, cabinet_id=cabinet.id)

    with pytest.raises(IsolationViolationError):
        garde.autoriser_lecture(contexte=ctx_cabinet, organization_id=org.id)

    mandat = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_SEULE,
        acteur_id=acteur_id,
    )
    service.activer_mandat(mandat_id=mandat.id, acteur_id=acteur_id)

    garde.autoriser_lecture(contexte=ctx_cabinet, organization_id=org.id)
    with pytest.raises(IsolationViolationError):
        garde.autoriser_ecriture(contexte=ctx_cabinet, organization_id=org.id)