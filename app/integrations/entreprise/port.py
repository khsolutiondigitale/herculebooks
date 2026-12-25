from __future__ import annotations

from typing import Protocol

from app.integrations.base import ResultatConnecteur


class EntreprisePort(Protocol):
    """Contrat commun pour récupérer les infos d'une entreprise (mock ou API .gouv)."""

    def rechercher_par_siren(self, siren: str) -> ResultatConnecteur:
        ...

    def rechercher_par_siret(self, siret: str) -> ResultatConnecteur:
        ...