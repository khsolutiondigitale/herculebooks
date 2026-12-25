from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class ModeConnecteur(str, Enum):
    MOCK = "mock"
    LIVE = "live"


class ErreurConnecteur(RuntimeError):
    """Erreur levée lorsqu'un connecteur externe échoue ou n'est pas configuré."""


@dataclass(frozen=True)
class ResultatConnecteur:
    """Réponse normalisée d'un connecteur (traçable dans journal_audit)."""

    source: str
    mode: ModeConnecteur
    donnees: dict[str, Any]
    statut_http: int | None = None
    recupere_le: datetime = datetime.now(timezone.utc)

    def vers_audit(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "mode": self.mode.value,
            "statut_http": self.statut_http,
            "recupere_le": self.recupere_le.isoformat(),
        }


def lire_mode_connecteur(env_var: str = "API_PROVIDER_MODE") -> ModeConnecteur:
    valeur = os.getenv(env_var, ModeConnecteur.MOCK.value).strip().lower()
    if valeur == ModeConnecteur.LIVE.value:
        return ModeConnecteur.LIVE
    return ModeConnecteur.MOCK