from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

from app.modules.tenancy_mandates.domain import (
    EntreeJournalAudit,
    JournalAuditAppendOnly,
)
from .storage import AuditFileStore


@dataclass(frozen=True)
class _ActionValeur:
    value: str


def _parse_action(valeur: object) -> object:
    if hasattr(valeur, "value"):
        return valeur
    return _ActionValeur(value=str(valeur))


def _to_str_uuid(val: object) -> str | None:
    if val is None:
        return None
    return str(val)


def _hash_normalise(entree: EntreeJournalAudit) -> str:
    payload = {
        "id": str(entree.id),
        "organization_id": _to_str_uuid(entree.organization_id),
        "cabinet_id": _to_str_uuid(entree.cabinet_id),
        "acteur_id": str(entree.acteur_id),
        "action": entree.action.value if hasattr(entree.action, "value") else str(entree.action),
        "cible_type": entree.cible_type,
        "cible_id": str(entree.cible_id),
        "avant_etat": entree.avant_etat,
        "apres_etat": entree.apres_etat,
        "horodatage_utc": (
            entree.horodatage_utc.isoformat()
            if hasattr(entree.horodatage_utc, "isoformat")
            else str(entree.horodatage_utc)
        ),
        "hash_precedent": entree.hash_precedent,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class JournalAuditPersistant(JournalAuditAppendOnly):
    """Journal d'audit chaîné en SHA-256 avec sauvegarde immédiate sur disque."""

    def __init__(self, fichier: Path) -> None:
        super().__init__()
        self._store = AuditFileStore(fichier=fichier)
        if fichier.exists():
            self._charger_depuis_disque(fichier)

    def _charger_depuis_disque(self, fichier: Path) -> None:
        lignes = fichier.read_text(encoding="utf-8").splitlines()
        for ligne in lignes:
            if not ligne.strip():
                continue
            data = json.loads(ligne)
            entree = EntreeJournalAudit(
                id=UUID(data["id"]),
                organization_id=UUID(data["organization_id"]) if data["organization_id"] else None,
                cabinet_id=UUID(data["cabinet_id"]) if data["cabinet_id"] else None,
                acteur_id=UUID(data["acteur_id"]),
                action=_parse_action(data["action"]),
                cible_type=data["cible_type"],
                cible_id=UUID(data["cible_id"]),
                avant_etat=data["avant_etat"],
                apres_etat=data["apres_etat"],
                horodatage_utc=datetime.fromisoformat(data["horodatage_utc"]),
                hash_precedent=data["hash_precedent"],
                hash_chainage=data["hash_chainage"],
            )
            self._entrees.append(entree)

        hash_attendu_precedent = "GENESIS"
        for index, entree in enumerate(self._entrees):
            if entree.hash_precedent != hash_attendu_precedent:
                raise ValueError(f"Cassure de chaînage à l'entrée {index} (id={entree.id}).")
            if entree.hash_chainage != _hash_normalise(entree):
                raise ValueError(f"Altération du contenu à l'entrée {index} (id={entree.id}).")
            hash_attendu_precedent = entree.hash_chainage

    def enregistrer(self, **kwargs) -> EntreeJournalAudit:
        entree = super().enregistrer(**kwargs)
        self._store.ajouter(entree)
        return entree