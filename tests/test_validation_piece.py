import json
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.tenancy_mandates.ingestion_ia import PipelineIngestionIA

ORG, ACTEUR, PIECE = uuid4(), uuid4(), uuid4()

def _ligne(**kw):
    base = dict(
        statut_traitement="A_REVISER", type_document_ia="FACTURE_ACHAT",
        fournisseur_nom="SARL TEST", date_document="2026-12-23",
        periode_cible="2026-12", montant_ht=Decimal("100.00"),
        montant_tva=Decimal("20.00"), montant_ttc=Decimal("120.00"),
        journal_suggere="AC", compte_charge_pcg="607000",
        compte_tva_pcg="445660", compte_tiers_pcg="401000",
        confiance_ia=Decimal("0.500"), anomalies_json='["SIREN_MANQUANT"]',
        extraction_brute_json=json.dumps({"lignes_tva": [
            {"taux": "20.00", "base_ht": "100.00", "montant_tva": "20.00"}]}),
        ecriture_brouillard_id=None, sha256_hash="a" * 64,
        nom_fichier="facture.pdf", source_ref=None)
    base.update(kw)
    return tuple(base.values())

class _Conn:
    def __init__(self, row):
        self.row, self.calls, self._sql = row, [], ""
    def execute(self, sql, params=None):
        self.calls.append((sql, params)); self._sql = sql; return self
    def fetchone(self):
        return self.row if "FROM pieces_justificatives" in self._sql else None

class _Moteur:
    def __init__(self):
        self.kwargs = None
    def creer_ecriture(self, **kwargs):
        self.kwargs = kwargs
        return type("E", (), {"id": uuid4()})()

def _pipeline(tmp_path, row):
    conn, moteur = _Conn(row), _Moteur()
    return (PipelineIngestionIA(conn=conn, moteur_compta=moteur,
            stockage_dir=tmp_path), conn, moteur)

def test_valider_piece_a_reviser(tmp_path):
    pipeline, conn, moteur = _pipeline(tmp_path, _ligne())
    res = pipeline.valider_piece(organization_id=ORG, acteur_id=ACTEUR, piece_id=PIECE)
    assert res.statut_traitement == "VALIDE_EXPERT"
    assert res.ecriture_brouillard_id is not None
    assert moteur.kwargs["journal_code"] == "AC"
    assert sum(l.debit for l in moteur.kwargs["lignes"]) == Decimal("120.00")
    assert any("VALIDE_EXPERT" in sql for sql, _ in conn.calls)

def test_valider_avec_corrections_montants(tmp_path):
    pipeline, conn, moteur = _pipeline(
        tmp_path, _ligne(montant_ht=None, montant_tva=None, montant_ttc=None))
    res = pipeline.valider_piece(
        organization_id=ORG, acteur_id=ACTEUR, piece_id=PIECE,
        corrections={"montant_ht": "200.00", "montant_tva": "40.00",
                     "montant_ttc": "240.00"})
    assert res.statut_traitement == "VALIDE_EXPERT"
    assert sum(l.credit for l in moteur.kwargs["lignes"]) == Decimal("240.00")

def test_valider_sans_montants_refuse(tmp_path):
    pipeline, _, moteur = _pipeline(tmp_path, _ligne(montant_ttc=None))
    with pytest.raises(ValueError, match="MONTANTS_MANQUANTS"):
        pipeline.valider_piece(organization_id=ORG, acteur_id=ACTEUR, piece_id=PIECE)
    assert moteur.kwargs is None

def test_valider_deja_comptabilisee_refuse(tmp_path):
    pipeline, _, _ = _pipeline(
        tmp_path, _ligne(statut_traitement="PRE_VALIDE_AUTO",
                         ecriture_brouillard_id=str(uuid4())))
    with pytest.raises(ValueError, match="PIECE_DEJA_COMPTABILISEE"):
        pipeline.valider_piece(organization_id=ORG, acteur_id=ACTEUR, piece_id=PIECE)

def test_rejeter_piece(tmp_path):
    pipeline, conn, _ = _pipeline(
        tmp_path, _ligne()[:2])  # statut + ecriture None via _ligne tronquee
    conn.row = ("A_REVISER", None)
    assert pipeline.rejeter_piece(organization_id=ORG, piece_id=PIECE) == "REJETEE"
    assert any("REJETEE" in sql for sql, _ in conn.calls)

class _ConnListe(_Conn):
    def __init__(self, rows):
        super().__init__(None); self.rows = rows
    def fetchall(self):
        return self.rows

def test_lister_pieces_a_reviser(tmp_path):
    row = (PIECE, "MAIL_IMAP", None, "facture.pdf", "A_REVISER", "FACTURE_ACHAT",
           "SARL TEST", None, "2026-12-23", "2026-12", Decimal("100.00"),
           Decimal("20.00"), Decimal("120.00"), "EUR", "AC", "607000",
           "445660", "401000", Decimal("0.500"), '["SIREN_MANQUANT"]', None,
           "2026-12-23T10:00:00+00:00")
    conn = _ConnListe([row])
    pipeline = PipelineIngestionIA(conn=conn, moteur_compta=_Moteur(),
                                   stockage_dir=tmp_path)
    pieces = pipeline.lister_pieces(organization_id=ORG)
    assert len(pieces) == 1
    assert pieces[0]["piece_id"] == PIECE
    assert pieces[0]["anomalies"] == ["SIREN_MANQUANT"]
    assert conn.calls[0][1] == (str(ORG), "A_REVISER", 50)

def test_lister_statut_inconnu_refuse(tmp_path):
    pipeline, _, _ = _pipeline(tmp_path, _ligne())
    with pytest.raises(ValueError, match="STATUT_INCONNU"):
        pipeline.lister_pieces(organization_id=ORG, statut="A_VERIFIER")

def test_source_type_inconnu_refuse(tmp_path):
    pipeline, conn, _ = _pipeline(tmp_path, _ligne())
    with pytest.raises(ValueError, match="SOURCE_TYPE_INCONNU"):
        pipeline.ingerere_piece(
            organization_id=ORG, acteur_id=ACTEUR, source_type="MAIL",
            nom_fichier="f.pdf", mime_type="application/pdf",
            contenu_bytes=b"%PDF", periode_cible="2026-12")
    assert conn.calls == []
