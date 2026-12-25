from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Any
from uuid import UUID, uuid4


class StatutCompteCabinet(str, Enum):
    ACTIF = "actif"
    SUSPENDU = "suspendu"


class StatutAbonnement(str, Enum):
    ACTIF = "actif"
    IMPAYE_SUSPENDU = "impaye_suspendu"
    RESILIE = "resilie"


class StatutDossier(str, Enum):
    ACTIF = "actif"
    LECTURE_GEL_ECRITURE = "lecture_gel_ecriture"
    CLOTURE = "cloture"


class InitiateurMandat(str, Enum):
    CLIENT = "client"
    CABINET = "cabinet"


class StatutMandat(str, Enum):
    INVITE = "invite"
    ACTIF = "actif"
    REVOQUE = "revoque"


class NiveauAccesMandat(str, Enum):
    LECTURE_SEULE = "lecture_seule"
    LECTURE_ECRITURE = "lecture_ecriture"


class ActionAudit(str, Enum):
    ORGANISATION_CREEE = "ORGANISATION_CREEE"
    CABINET_CREE = "CABINET_CREE"
    MANDAT_INVITE = "MANDAT_INVITE"
    MANDAT_ACTIVE = "MANDAT_ACTIVE"
    MANDAT_REVOQUE = "MANDAT_REVOQUE"
    ABONNEMENT_STATUT_CHANGE = "ABONNEMENT_STATUT_CHANGE"


class DomainError(Exception):
    """Erreur metier deterministe."""


class IsolationViolationError(DomainError):
    """Acces ou ecriture hors perimetre autorise."""


class MandatConflictError(DomainError):
    """Conflit sur l'unicite du mandat actif en ecriture."""


class DossierGelEcritureError(DomainError):
    """Ecriture bloquee par lecture_gel_ecriture."""


@dataclass(frozen=True)
class Cabinet:
    id: UUID
    nom: str
    siren: str
    statut_compte: StatutCompteCabinet
    date_creation: datetime


@dataclass(frozen=True)
class Organisation:
    id: UUID
    siret: str
    raison_sociale: str
    statut_dossier: StatutDossier
    statut_abonnement: StatutAbonnement
    date_creation: datetime


@dataclass(frozen=True)
class MandatCabinet:
    id: UUID
    organization_id: UUID
    cabinet_id: UUID
    initiateur: InitiateurMandat
    statut_mandat: StatutMandat
    niveau_acces: NiveauAccesMandat
    date_effet: datetime
    date_fin: datetime | None = None


@dataclass(frozen=True)
class EntreeJournalAudit:
    id: UUID
    organization_id: UUID
    cabinet_id: UUID | None
    acteur_id: UUID
    action: ActionAudit
    cible_type: str
    cible_id: str
    avant_etat: dict[str, Any] | None
    apres_etat: dict[str, Any] | None
    horodatage_utc: datetime
    hash_precedent: str
    hash_chainage: str


def calculer_hash_audit(
    *,
    entree_id: UUID,
    organization_id: UUID,
    cabinet_id: UUID | None,
    acteur_id: UUID,
    action: ActionAudit,
    cible_type: str,
    cible_id: str,
    avant_etat: dict[str, Any] | None,
    apres_etat: dict[str, Any] | None,
    horodatage_utc: datetime,
    hash_precedent: str,
) -> str:
    payload = {
        "id": str(entree_id),
        "organization_id": str(organization_id),
        "cabinet_id": str(cabinet_id) if cabinet_id else None,
        "acteur_id": str(acteur_id),
        "action": action.value,
        "cible_type": cible_type,
        "cible_id": cible_id,
        "avant_etat": avant_etat,
        "apres_etat": apres_etat,
        "horodatage_utc": horodatage_utc.isoformat(),
        "hash_precedent": hash_precedent,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


@dataclass
class JournalAuditAppendOnly:
    _entrees: list[EntreeJournalAudit] = field(default_factory=list)

    def enregistrer(
        self,
        *,
        organization_id: UUID,
        cabinet_id: UUID | None,
        acteur_id: UUID,
        action: ActionAudit,
        cible_type: str,
        cible_id: str,
        avant_etat: dict[str, Any] | None,
        apres_etat: dict[str, Any] | None,
    ) -> EntreeJournalAudit:
        now = datetime.now(timezone.utc)
        precedent = self._entrees[-1].hash_chainage if self._entrees else "GENESIS"
        entree_id = uuid4()
        empreinte = calculer_hash_audit(
            entree_id=entree_id,
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=action,
            cible_type=cible_type,
            cible_id=cible_id,
            avant_etat=avant_etat,
            apres_etat=apres_etat,
            horodatage_utc=now,
            hash_precedent=precedent,
        )
        entree = EntreeJournalAudit(
            id=entree_id,
            organization_id=organization_id,
            cabinet_id=cabinet_id,
            acteur_id=acteur_id,
            action=action,
            cible_type=cible_type,
            cible_id=cible_id,
            avant_etat=avant_etat,
            apres_etat=apres_etat,
            horodatage_utc=now,
            hash_precedent=precedent,
            hash_chainage=empreinte,
        )
        self._entrees.append(entree)
        return entree