from uuid import uuid4

from fastapi.testclient import TestClient

from app.api import main as api_main
from app.integrations.entreprise.recherche_gouv import (
    ClientRechercheEntreprises,
    EntrepriseEnrichie,
)


def test_route_enrichir_entreprise_200_et_401(monkeypatch) -> None:
    client = TestClient(api_main.app)
    siret = "44306184100047"

    # Sans X-Actor-Id -> 401
    assert client.get(f"/entreprises/{siret}/enrichir").status_code == 401

    class _FakeClient(ClientRechercheEntreprises):
        def rechercher_par_siret(self, siret_arg: str):
            return EntrepriseEnrichie(
                siret=siret_arg,
                siren=siret_arg[:9],
                raison_sociale="GOOGLE FRANCE",
                forme_juridique="5710",
                tranche_effectif="32",
                etat_administratif="ACTIF",
            )

    monkeypatch.setattr(api_main, "_client_entreprises", _FakeClient())

    r = client.get(
        f"/entreprises/{siret}/enrichir",
        headers={"X-Actor-Id": str(uuid4())},
    )
    assert r.status_code == 200
    assert r.json()["raison_sociale"] == "GOOGLE FRANCE"