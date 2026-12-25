from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.domain import (
    ActionAudit,
    InitiateurMandat,
    NiveauAccesMandat,
)
from app.modules.tenancy_mandates.service import TenancyMandateService


@dataclass
class _AuditFake:
    entries: list[dict[str, Any]] = field(default_factory=list)

    def enregistrer(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


@dataclass
class _PostgresRecorderFake:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def enregistrer_transition(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return kwargs


def test_service_appelle_postgres_audit_sur_invitation_et_revocation() -> None:
    audit = _AuditFake()
    pg_recorder = _PostgresRecorderFake()
    service = TenancyMandateService(audit=audit, postgres_audit=pg_recorder)

    acteur_id: UUID = uuid4()
    cabinet = service.creer_cabinet(nom="Cabinet Test", siren="123456789", acteur_id=acteur_id)
    org = service.creer_organisation(
        siret="12345678900011",
        raison_sociale="Client Test",
        acteur_id=acteur_id,
    )

    mandat = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur_id,
    )
    service.revoquer_mandat(mandat_id=mandat.id, acteur_id=acteur_id)

    actions = [c["action"] for c in pg_recorder.calls]
    assert ActionAudit.MANDAT_INVITE.value in actions
    assert ActionAudit.MANDAT_REVOQUE.value in actions