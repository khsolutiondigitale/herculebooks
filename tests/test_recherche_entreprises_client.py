import json

from app.integrations.entreprise.recherche_gouv import ClientRechercheEntreprises


def test_recherche_siret_normalise_reponse() -> None:
    payload = {
        "results": [
            {
                "siren": "443061841",
                "nom_complet": "GOOGLE FRANCE",
                "nature_juridique": "5710",
                "etat_administratif": "A",
                "siege": {
                    "siret": "44306184100047",
                    "tranche_effectif_salarie": "32",
                },
            }
        ]
    }

    def fake_fetcher(url: str, timeout: float) -> bytes:
        assert "44306184100047" in url
        assert timeout == 2.0
        return json.dumps(payload).encode("utf-8")

    client = ClientRechercheEntreprises(timeout_secondes=2.0, fetcher=fake_fetcher)
    res = client.rechercher_par_siret("44306184100047")

    assert res is not None
    assert res.siret == "44306184100047"
    assert res.siren == "443061841"
    assert res.raison_sociale == "GOOGLE FRANCE"
    assert res.forme_juridique == "5710"
    assert res.tranche_effectif == "32"
    assert res.etat_administratif == "ACTIF"


def test_recherche_siret_gere_erreur_reseau_sans_lever() -> None:
    def failing_fetcher(url: str, timeout: float) -> bytes:
        raise TimeoutError("timeout")

    client = ClientRechercheEntreprises(fetcher=failing_fetcher)
    assert client.rechercher_par_siret("44306184100047") is None
def test_recherche_siren_et_rejet_si_siren_different() -> None:
    payload = {"results": [{"siren": "804096865", "nom_complet": "AUTOMOTIVE GLASS NORD",
                             "etat_administratif": "A",
                             "siege": {"siret": "80409686500017"}}]}
    client = ClientRechercheEntreprises(
        fetcher=lambda url, timeout: json.dumps(payload).encode("utf-8"))
    res = client.rechercher_par_siren("804 096 865")
    assert res is not None and res.siren == "804096865"
    assert res.siret == "80409686500017"
    assert client.rechercher_par_siren("123456789") is None
    assert client.rechercher_par_siren("123") is None
