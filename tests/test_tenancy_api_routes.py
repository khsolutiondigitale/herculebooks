from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from app.api.tenancy_routes import (
    ecrire_dossier_organisation,
    lire_dossier_organisation,
)
from app.modules.tenancy_mandates.domain import (
    InitiateurMandat,
    NiveauAccesMandat,
    StatutAbonnement,
)
from app.modules.tenancy_mandates.permissions import GardeAccesTenant
from app.modules.tenancy_mandates.service import TenancyMandateService


@dataclass
class _AuditFake:
    entries: list[dict[str, Any]] = field(default_factory=list)

    def enregistrer(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def test_api_routes_codes_200_400_403_et_423() -> None:
    service = TenancyMandateService(audit=_AuditFake())
    garde = GardeAccesTenant(service=service)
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
    cabinet = service.creer_cabinet(nom="Cabinet Alpha", siren="987654321", acteur_id=acteur_id)

    # 400 : en-tête obligatoire manquant
    res_400 = lire_dossier_organisation(
        garde=garde,
        headers={},
        organization_id=org_a.id,
    )
    assert res_400.status_code == 400

    # 200 : accès direct org_a
    headers_a = {
        "X-Actor-Id": str(acteur_id),
        "X-Organization-Id": str(org_a.id),
    }
    assert lire_dossier_organisation(garde=garde, headers=headers_a, organization_id=org_a.id).status_code == 200
    assert ecrire_dossier_organisation(garde=garde, headers=headers_a, organization_id=org_a.id).status_code == 200

    # 403 : tentative d'accès croisé vers org_b
    res_403 = lire_dossier_organisation(garde=garde, headers=headers_a, organization_id=org_b.id)
    assert res_403.status_code == 403

    # Mandat cabinet en lecture seule -> 200 en lecture, 403 en écriture
    mandat = service.inviter_mandat(
        organization_id=org_b.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_SEULE,
        acteur_id=acteur_id,
    )
    service.activer_mandat(mandat_id=mandat.id, acteur_id=acteur_id)

    headers_cab = {
        "X-Actor-Id": str(acteur_id),
        "X-Cabinet-Id": str(cabinet.id),
    }
    assert lire_dossier_organisation(garde=garde, headers=headers_cab, organization_id=org_b.id).status_code == 200
    assert ecrire_dossier_organisation(garde=garde, headers=headers_cab, organization_id=org_b.id).status_code == 403

    # 423 : gel en écriture après impayé/suspension
    service.changer_statut_abonnement(
        organization_id=org_a.id,
        nouveau_statut=StatutAbonnement.IMPAYE_SUSPENDU,
        acteur_id=acteur_id,
    )
    assert lire_dossier_organisation(garde=garde, headers=headers_a, organization_id=org_a.id).status_code == 200
    assert ecrire_dossier_organisation(garde=garde, headers=headers_a, organization_id=org_a.id).status_code == 423