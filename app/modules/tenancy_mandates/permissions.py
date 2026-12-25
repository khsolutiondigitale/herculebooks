from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from .domain import IsolationViolationError, MandatCabinet
from .service import TenancyMandateService


@dataclass(frozen=True)
class ContexteAccesTenant:
    """Identité vérifiée de l'appelant pour une requête ou un cas d'usage."""

    acteur_id: UUID
    cabinet_id: UUID | None = None
    acteur_organization_id: UUID | None = None


@dataclass
class GardeAccesTenant:
    """Point d'entrée unique pour contrôler l'isolation par organisation et les mandats."""

    service: TenancyMandateService

    def autoriser_lecture(
        self,
        *,
        contexte: ContexteAccesTenant,
        organization_id: UUID,
    ) -> MandatCabinet | None:
        return self._verifier(
            contexte=contexte,
            organization_id=organization_id,
            exiger_ecriture=False,
        )

    def autoriser_ecriture(
        self,
        *,
        contexte: ContexteAccesTenant,
        organization_id: UUID,
    ) -> MandatCabinet | None:
        mandat = self._verifier(
            contexte=contexte,
            organization_id=organization_id,
            exiger_ecriture=True,
        )
        self.service.verifier_droit_ecriture_client(organization_id=organization_id)
        return mandat

    def _verifier(
        self,
        *,
        contexte: ContexteAccesTenant,
        organization_id: UUID,
        exiger_ecriture: bool,
    ) -> MandatCabinet | None:
        if contexte.cabinet_id is not None:
            return self.service.verifier_mandat_cabinet(
                organization_id=organization_id,
                cabinet_id=contexte.cabinet_id,
                exiger_ecriture=exiger_ecriture,
            )

        if contexte.acteur_organization_id != organization_id:
            raise IsolationViolationError(
                "Accès refusé : l'organisation demandée ne correspond pas au tenant de l'acteur."
            )

        self.service._organisation_requise(organization_id)
        return None