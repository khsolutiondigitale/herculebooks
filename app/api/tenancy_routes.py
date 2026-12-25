from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.modules.tenancy_mandates.domain import (
    DossierGelEcritureError,
    IsolationViolationError,
)
from app.modules.tenancy_mandates.permissions import (
    ContexteAccesTenant,
    GardeAccesTenant,
)


@dataclass(frozen=True)
class ReponseApi:
    status_code: int
    payload: dict[str, Any]


def construire_contexte_depuis_headers(headers: dict[str, str]) -> ContexteAccesTenant:
    normalises = {k.lower(): v.strip() for k, v in headers.items() if v and v.strip()}
    acteur_raw = normalises.get("x-actor-id")
    if not acteur_raw:
        raise ValueError("En-tête X-Actor-Id obligatoire.")

    cabinet_raw = normalises.get("x-cabinet-id")
    org_raw = normalises.get("x-organization-id")

    return ContexteAccesTenant(
        acteur_id=UUID(acteur_raw),
        cabinet_id=UUID(cabinet_raw) if cabinet_raw else None,
        acteur_organization_id=UUID(org_raw) if org_raw else None,
    )


def lire_dossier_organisation(
    *,
    garde: GardeAccesTenant,
    headers: dict[str, str],
    organization_id: UUID,
) -> ReponseApi:
    try:
        contexte = construire_contexte_depuis_headers(headers)
        mandat = garde.autoriser_lecture(
            contexte=contexte,
            organization_id=organization_id,
        )
        return ReponseApi(
            status_code=200,
            payload={
                "organization_id": str(organization_id),
                "mode": "lecture",
                "mandat_id": str(mandat.id) if mandat else None,
            },
        )
    except ValueError as exc:
        return ReponseApi(status_code=400, payload={"erreur": str(exc)})
    except IsolationViolationError as exc:
        return ReponseApi(status_code=403, payload={"erreur": str(exc)})
    except DossierGelEcritureError as exc:
        return ReponseApi(status_code=423, payload={"erreur": str(exc)})


def ecrire_dossier_organisation(
    *,
    garde: GardeAccesTenant,
    headers: dict[str, str],
    organization_id: UUID,
) -> ReponseApi:
    try:
        contexte = construire_contexte_depuis_headers(headers)
        mandat = garde.autoriser_ecriture(
            contexte=contexte,
            organization_id=organization_id,
        )
        return ReponseApi(
            status_code=200,
            payload={
                "organization_id": str(organization_id),
                "mode": "ecriture",
                "mandat_id": str(mandat.id) if mandat else None,
            },
        )
    except ValueError as exc:
        return ReponseApi(status_code=400, payload={"erreur": str(exc)})
    except IsolationViolationError as exc:
        return ReponseApi(status_code=403, payload={"erreur": str(exc)})
    except DossierGelEcritureError as exc:
        return ReponseApi(status_code=423, payload={"erreur": str(exc)})