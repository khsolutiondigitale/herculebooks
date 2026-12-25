from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from .domain import Cabinet, MandatCabinet, Organisation


class MandateRepository(Protocol):
    """Contrat de stockage pour cabinets, organisations et mandats."""

    def save_cabinet(self, cabinet: Cabinet) -> None: ...
    def get_cabinet(self, cabinet_id: UUID) -> Cabinet | None: ...
    def save_organisation(self, organisation: Organisation) -> None: ...
    def get_organisation(self, organization_id: UUID) -> Organisation | None: ...
    def save_mandat(self, mandat: MandatCabinet) -> None: ...
    def get_mandat(self, mandat_id: UUID) -> MandatCabinet | None: ...
    def list_mandats_organisation(self, organization_id: UUID) -> list[MandatCabinet]: ...


@dataclass
class InMemoryMandateRepository:
    """Implémentation mémoire pour les tests locaux et le développement."""

    cabinets: dict[UUID, Cabinet] = field(default_factory=dict)
    organisations: dict[UUID, Organisation] = field(default_factory=dict)
    mandats: dict[UUID, MandatCabinet] = field(default_factory=dict)

    def save_cabinet(self, cabinet: Cabinet) -> None:
        self.cabinets[cabinet.id] = cabinet

    def get_cabinet(self, cabinet_id: UUID) -> Cabinet | None:
        return self.cabinets.get(cabinet_id)

    def save_organisation(self, organisation: Organisation) -> None:
        self.organisations[organisation.id] = organisation

    def get_organisation(self, organization_id: UUID) -> Organisation | None:
        return self.organisations.get(organization_id)

    def save_mandat(self, mandat: MandatCabinet) -> None:
        self.mandats[mandat.id] = mandat

    def get_mandat(self, mandat_id: UUID) -> MandatCabinet | None:
        return self.mandats.get(mandat_id)

    def list_mandats_organisation(self, organization_id: UUID) -> list[MandatCabinet]:
        return [m for m in self.mandats.values() if m.organization_id == organization_id]