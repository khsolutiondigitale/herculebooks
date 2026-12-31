from dataclasses import dataclass
from decimal import Decimal
from uuid import uuid4

from app.integrations.entreprise.recherche_gouv import EntrepriseEnrichie
from app.modules.tenancy_mandates.ingestion_ia import PipelineIngestionIA

class _Conn:
    def __init__(self, tiers_id_existant=None):
        self.calls = []
        self._sql = ""
        self._params = None
        self.tiers_id_existant = tiers_id_existant
    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        self._sql = sql
        self._params = params
        return self
    def fetchone(self):
        if "INSERT INTO tiers_commerciaux" in self._sql:
            return (self.tiers_id_existant or self._params[0],
                    self._params[3], self._params[6])
        return None  # ni doublon, ni tiers existant

class _Extracteur:
    def __init__(self, extraction):
        self._e = extraction
    def extraire(self, **kwargs):
        return dict(self._e)

class _Moteur:
    def __init__(self):
        self.lignes = None
    def creer_ecriture(self, **kwargs):
        self.lignes = kwargs["lignes"]
        return type("E", (), {"id": uuid4()})()

class _Client:
    def rechercher_par_siren(self, siren):
        assert siren == "804096865"
        return EntrepriseEnrichie(
            siret="80409686500017", siren=siren,
            raison_sociale="AUTOMOTIVE GLASS NORD",
            forme_juridique="5499", tranche_effectif=None,
            etat_administratif="ACTIF")
    def rechercher_par_siret(self, siret):
        raise AssertionError("pas de SIRET extrait")

_BASE = {
    "type_document": "FACTURE_ACHAT", "journal_suggere": "AC",
    "fournisseur_nom": "SARL AUTOMOTIVE GLASS NORD",
    "fournisseur_siret": None, "fournisseur_siren": "804096865",
    "date_document": "2026-12-23", "montant_ht": "316.12",
    "montant_tva": "63.22", "montant_ttc": "379.34",
    "compte_charge_pcg": "607000", "compte_tva_pcg": "445660",
    "compte_tiers_pcg": "401000", "confiance_ia": "0.950",
}

def _ingerer(tmp_path, extraction, conn=None):
    conn, moteur = conn or _Conn(), _Moteur()
    pipeline = PipelineIngestionIA(
        conn=conn, moteur_compta=moteur, stockage_dir=tmp_path,
        extracteur=_Extracteur(extraction), client_entreprises=_Client())
    res = pipeline.ingerere_piece(
        organization_id=uuid4(), acteur_id=uuid4(), source_type="MAIL",
        nom_fichier="facture.pdf", mime_type="application/pdf",
        contenu_bytes=b"%PDF-fake", periode_cible="2026-12")
    return res, conn, moteur

def test_tiers_inconnu_cree_auto_via_siren(tmp_path):
    res, conn, moteur = _ingerer(tmp_path, _BASE)
    inserts = [c for c in conn.calls if "INSERT INTO tiers_commerciaux" in c[0]]
    assert len(inserts) == 1
    params = inserts[0][1]
    assert params[3] == "F804096865"          # code_tiers
    assert params[5] == "80409686500017"      # siret du siege
    assert params[6] == "401804096865"        # compte auxiliaire
    assert moteur.lignes[-1].compte_pcg == "401804096865"
    assert res.anomalies == []
    assert res.statut_traitement == "EXTRAITE_AUTO_BROUILLARD"

def test_siren_manquant_bloque(tmp_path):
    extraction = dict(_BASE, fournisseur_siren=None)
    res, conn, moteur = _ingerer(tmp_path, extraction)
    assert "SIREN_MANQUANT" in res.anomalies
    assert moteur.lignes is None
    assert res.statut_traitement == "A_VERIFIER"


def test_conflit_tiers_recupere_id_existant(tmp_path):
    id_existant = str(uuid4())
    res, conn, moteur = _ingerer(
        tmp_path, _BASE, conn=_Conn(tiers_id_existant=id_existant))
    piece = [c for c in conn.calls if "INSERT INTO pieces_justificatives" in c[0]][0]
    assert id_existant in piece[1][-3]  # extraction_brute_json
    assert res.anomalies == []
