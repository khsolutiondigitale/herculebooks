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
