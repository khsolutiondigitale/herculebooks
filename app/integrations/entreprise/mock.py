from __future__ import annotations

from app.integrations.base import ModeConnecteur, ResultatConnecteur


class MockEntrepriseClient:
    """Adaptateur local sans réseau pour développer en attendant l'habilitation API."""

    def rechercher_par_siren(self, siren: str) -> ResultatConnecteur:
        net = "".join(ch for ch in siren if ch.isdigit())
        return ResultatConnecteur(
            source="api.gouv.entreprise.mock",
            mode=ModeConnecteur.MOCK,
            statut_http=200,
            donnees={
                "siren": net,
                "denomination": f"Organisation Mock {net[:6] or '000000'}",
                "actif": True,
            },
        )

    def rechercher_par_siret(self, siret: str) -> ResultatConnecteur:
        net = "".join(ch for ch in siret if ch.isdigit())
        return ResultatConnecteur(
            source="api.gouv.entreprise.mock",
            mode=ModeConnecteur.MOCK,
            statut_http=200,
            donnees={
                "siret": net,
                "siren": net[:9],
                "denomination": f"Établissement Mock {net[:6] or '000000'}",
                "actif": True,
            },
        )