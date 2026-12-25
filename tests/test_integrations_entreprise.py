from __future__ import annotations

import pytest

from app.integrations.base import ModeConnecteur, lire_mode_connecteur
from app.integrations.entreprise import EntreprisePort, MockEntrepriseClient


def test_lire_mode_connecteur_par_defaut_et_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_PROVIDER_MODE", raising=False)
    assert lire_mode_connecteur() is ModeConnecteur.MOCK

    monkeypatch.setenv("API_PROVIDER_MODE", "LIVE")
    assert lire_mode_connecteur() is ModeConnecteur.LIVE


def test_mock_entreprise_client_respecte_le_port_et_audit() -> None:
    client: EntreprisePort = MockEntrepriseClient()

    res_siren = client.rechercher_par_siren("123 456 789")
    assert res_siren.mode is ModeConnecteur.MOCK
    assert res_siren.statut_http == 200
    assert res_siren.donnees["siren"] == "123456789"
    assert res_siren.vers_audit()["mode"] == "mock"

    res_siret = client.rechercher_par_siret("12345678900011")
    assert res_siret.donnees["siren"] == "123456789"
    assert res_siret.donnees["siret"] == "12345678900011"