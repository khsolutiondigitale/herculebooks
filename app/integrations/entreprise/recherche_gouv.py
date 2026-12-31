from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Callable
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class EntrepriseEnrichie:
    siret: str
    siren: str
    raison_sociale: str
    forme_juridique: str | None
    tranche_effectif: str | None
    etat_administratif: str
    source: str = "recherche-entreprises.api.gouv.fr"


class ClientRechercheEntreprises:
    BASE_URL = "https://recherche-entreprises.api.gouv.fr/search"

    def __init__(
        self,
        *,
        timeout_secondes: float = 5.0,
        fetcher: Callable[[str, float], bytes] | None = None,
    ) -> None:
        self.timeout_secondes = timeout_secondes
        self._fetcher = fetcher or self._fetcher_defaut

    @staticmethod
    def _fetcher_defaut(url: str, timeout: float) -> bytes:
        req = Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "KH-Solutions/1.0"},
        )
        with urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def rechercher_par_siret(self, siret: str) -> EntrepriseEnrichie | None:
        siret_clean = "".join(ch for ch in siret if ch.isdigit())
        if len(siret_clean) != 14:
            return None
        return self._rechercher(siret_clean, siren_attendu=siret_clean[:9])

    def rechercher_par_siren(self, siren: str) -> EntrepriseEnrichie | None:
        siren_clean = "".join(ch for ch in siren if ch.isdigit())
        if len(siren_clean) != 9:
            return None
        return self._rechercher(siren_clean, siren_attendu=siren_clean)

    def _rechercher(
        self, requete: str, *, siren_attendu: str
    ) -> EntrepriseEnrichie | None:
        params = urlencode({"q": requete, "per_page": 1})
        url = f"{self.BASE_URL}?{params}"

        try:
            raw = self._fetcher(url, self.timeout_secondes)
            data = json.loads(raw.decode("utf-8"))
        except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return None

        resultats = data.get("results") or []
        if not resultats:
            return None

        item = resultats[0]
        if str(item.get("siren") or "") != siren_attendu:
            return None
        siege = item.get("siege") or {}
        siret_trouve = str(siege.get("siret") or "")
        siren_trouve = siren_attendu
        nom = str(item.get("nom_complet") or item.get("nom_raison_sociale") or "").strip()
        if not nom:
            return None

        nature_juridique = item.get("nature_juridique")
        tranche = siege.get("tranche_effectif_salarie") or item.get("tranche_effectif_salarie")
        etat = str(item.get("etat_administratif") or "A").upper()

        return EntrepriseEnrichie(
            siret=siret_trouve,
            siren=siren_trouve,
            raison_sociale=nom,
            forme_juridique=str(nature_juridique) if nature_juridique is not None else None,
            tranche_effectif=str(tranche) if tranche is not None else None,
            etat_administratif="ACTIF" if etat in {"A", "ACTIF"} else "FERME",
        )