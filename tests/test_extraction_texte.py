from app.modules.tenancy_mandates.extraction_texte import extraire_texte_document
from app.modules.tenancy_mandates.ingestion_ia import ExtracteurHeuristiqueIA

def _pdf_avec_texte(texte: str) -> bytes:
    flux = f"BT /F1 12 Tf 50 750 Td ({texte}) Tj ET".encode()
    objets = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(flux)).encode() + b" >>\nstream\n" + flux + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    sortie = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, corps in enumerate(objets, start=1):
        offsets.append(len(sortie))
        sortie += f"{i} 0 obj\n".encode() + corps + b"\nendobj\n"
    debut_xref = len(sortie)
    sortie += f"xref\n0 {len(objets) + 1}\n".encode()
    sortie += b"0000000000 65535 f \n"
    for off in offsets:
        sortie += f"{off:010d} 00000 n \n".encode()
    sortie += (
        f"trailer\n<< /Size {len(objets) + 1} /Root 1 0 R >>\n"
        f"startxref\n{debut_xref}\n%%EOF"
    ).encode()
    return bytes(sortie)

def test_pdf_texte_extrait():
    pdf = _pdf_avec_texte("FACTURE fournisseur test montant")
    texte = extraire_texte_document(
        nom_fichier="facture.pdf", mime_type="application/pdf", contenu_bytes=pdf
    )
    assert texte is not None and "FACTURE" in texte

def test_pdf_illisible_retourne_none():
    assert extraire_texte_document(
        nom_fichier="x.pdf", mime_type="application/pdf", contenu_bytes=b"%PDF- pas un pdf"
    ) is None

def test_image_retourne_none_en_attendant_ocr():
    assert extraire_texte_document(
        nom_fichier="photo.jpg", mime_type="image/jpeg", contenu_bytes=b"\xff\xd8\xff\xe0"
    ) is None

def test_extracteur_lit_le_pdf_sans_texte_ocr():
    pdf = _pdf_avec_texte("FACTURE ACHAT TOTAL TTC 120.00 TVA 20.00 HT 100.00")
    resultat = ExtracteurHeuristiqueIA().extraire(
        nom_fichier="facture.pdf", mime_type="application/pdf", contenu_bytes=pdf
    )
    assert resultat["montant_ttc"] == "120.00"
    assert resultat["type_document"] == "FACTURE_ACHAT"

def _extraire(texte: str) -> dict:
    return ExtracteurHeuristiqueIA().extraire(
        nom_fichier="facture.pdf",
        mime_type="application/pdf",
        contenu_bytes=b"",
        texte_ocr=texte,
    )

def test_montants_format_francais():
    r = _extraire(
        "FACTURE\nSIRET 732 829 320 00074\nDate : 31/12/2026\n"
        "Total HT : 1 028,80\nTVA (20 %) : 205,76\nTotal TTC : 1 234,56 EUR"
    )
    assert r["montant_ht"] == "1028.80"
    assert r["montant_tva"] == "205.76"
    assert r["montant_ttc"] == "1234.56"
    assert r["date_document"] == "2026-12-31"
    assert r["fournisseur_siret"] == "73282932000074"

def test_date_en_lettres():
    r = _extraire("FACTURE du 12 janvier 2026\nTOTAL TTC 120,00")
    assert r["date_document"] == "2026-01-12"
    assert r["montant_ttc"] == "120.00"

def test_taux_tva_pas_pris_pour_montant():
    r = _extraire("FACTURE\nTVA 20%\nTOTAL TTC 120,00")
    assert r["montant_tva"] == "20.00"
    assert r["montant_ht"] == "100.00"

def test_contexte_mail_ne_masque_pas_le_pdf():
    pdf = _pdf_avec_texte("FACTURE ACHAT TOTAL TTC 120,00 TVA 20,00 HT 100,00")
    r = ExtracteurHeuristiqueIA().extraire(
        nom_fichier="facture.pdf",
        mime_type="application/pdf",
        contenu_bytes=pdf,
        texte_ocr="Votre facture est disponible\nfournisseur@example.fr\nMerci de votre confiance",
    )
    assert r["montant_ttc"] == "120.00"

def test_facture_reelle_tableau_tva():
    r = _extraire(
        "SARL AUTOMOTIVE GLASS NORD\nFACTURE\n989613\n23/12/2026\n"
        "Reglement : Carte Bancaire au 23/12/2026 d'un montant de 379,34 EUR\n"
        "TVA\nBASE TVA\nTaux\nMONTANT TVA\n1\n316,12\n20,00\n63,22\n"
        "TOTAL TTC\n379,34\nTotal\n316,12\n63,22"
    )
    assert r["montant_ttc"] == "379.34"
    assert r["montant_ht"] == "316.12"
    assert r["montant_tva"] == "63.22"
    assert r["date_document"] == "2026-12-23"
    assert r["compte_charge_pcg"] == "607000"

def test_tableau_tva_aplati_coherence():
    r = _extraire(
        "SARL AUTOMOTIVE GLASS NORD\nFACTURE 989613 23/12/2026\n"
        "N TVA IntraComm FR32804096865\n"
        "MONTANT TVA 1 316,12 20,00 63,22\nTOTAL TTC 379,34"
    )
    assert r["montant_ht"] == "316.12"
    assert r["montant_tva"] == "63.22"
    assert r["montants_incoherents"] is False
    assert r["fournisseur_siren"] == "804096865"

def test_faux_siret_telephones_rejete():
    r = _extraire("FACTURE\nTel 179 802 009 40556\nTOTAL TTC 120,00")
    assert r["fournisseur_siret"] is None



def test_tableau_tva_multi_taux():
    r = _extraire(
        "FOURNISSEUR X\nFACTURE 123 01/06/2026\n"
        "N TVA IntraComm FR32804096865\n"
        "TVA BASE TVA Taux MONTANT TVA\n"
        "1 100,00 20,00 20,00\n"
        "2 200,00 5,50 11,00\n"
        "TOTAL TTC\n331,00"
    )
    assert r["montant_ht"] == "300.00"
    assert r["montant_tva"] == "31.00"
    assert r["montant_ttc"] == "331.00"
    assert r["montants_incoherents"] is False

def test_lignes_tva_detail_extraction():
    r = _extraire(
        "FOURNISSEUR X\nFACTURE 123 01/06/2026\n"
        "TVA BASE TVA Taux MONTANT TVA\n"
        "1 100,00 20,00 20,00\n"
        "2 200,00 5,50 11,00\n"
        "TOTAL TTC\n331,00"
    )
    assert r["lignes_tva"] == [
        {"taux": "20.00", "base_ht": "100.00", "montant_tva": "20.00"},
        {"taux": "5.50", "base_ht": "200.00", "montant_tva": "11.00"},
    ]

def test_construire_lignes_ventilees_achat_multi_taux():
    from decimal import Decimal
    from app.modules.tenancy_mandates.ingestion_ia import construire_lignes_ventilees
    lignes = construire_lignes_ventilees(
        journal="AC", est_avoir=False, ht=Decimal("300.00"),
        tva_val=Decimal("31.00"), ttc=Decimal("331.00"),
        compte_charge="607000", compte_tva="445660", compte_tiers="401000",
        nom_tiers="X", nom_fichier="f.pdf",
        lignes_tva=[{"taux": "20.00", "base_ht": "100.00", "montant_tva": "20.00"},
                    {"taux": "5.50", "base_ht": "200.00", "montant_tva": "11.00"}])
    comptes = [(l.compte_pcg, str(l.debit), str(l.credit)) for l in lignes]
    assert comptes == [
        ("607000", "100.00", "0.00"), ("44566200", "20.00", "0.00"),
        ("607000", "200.00", "0.00"), ("44566055", "11.00", "0.00"),
        ("401000", "0.00", "331.00"),
    ]

def test_construire_lignes_ventilees_vente_avoir():
    from decimal import Decimal
    from app.modules.tenancy_mandates.ingestion_ia import construire_lignes_ventilees
    lignes = construire_lignes_ventilees(
        journal="VE", est_avoir=True, ht=Decimal("100.00"),
        tva_val=Decimal("20.00"), ttc=Decimal("120.00"),
        compte_charge="707000", compte_tva="445710", compte_tiers="411000",
        nom_tiers="X", nom_fichier="f.pdf",
        lignes_tva=[{"taux": "20.00", "base_ht": "100.00", "montant_tva": "20.00"}])
    comptes = [(l.compte_pcg, str(l.debit), str(l.credit)) for l in lignes]
    assert comptes == [
        ("707000", "100.00", "0.00"), ("44571200", "20.00", "0.00"),
        ("411000", "0.00", "120.00"),
    ]
