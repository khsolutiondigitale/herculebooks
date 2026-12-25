from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.audit.postgres_journal import PostgresAuditJournal


@dataclass
class MandateAuditRecorder:
    """Enregistre les transitions de mandats dans le journal PostgreSQL chaîné."""

    journal: PostgresAuditJournal
    cible_type: str = "MandatCabinet"

    def enregistrer_transition(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID | None,
        acteur_id: UUID,
        action: str,
        mandat_id: UUID | str,
        avant_etat: dict[str, Any] | None,
        apres_etat: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return self.journal.enregistrer_et_chainer(
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=action,
            cible_type=self.cible_type,
            cible_id=str(mandat_id),
            avant_etat=avant_etat,
            apres_etat=apres_etat,
        )