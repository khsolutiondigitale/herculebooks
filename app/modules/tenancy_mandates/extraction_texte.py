"""Extraction de texte brut depuis une piece jointe (PDF texte, texte plain).

Retourne None quand aucun texte exploitable n'est trouve (scan, photo) :
c'est le signal pour brancher plus tard un extracteur OCR/vision.
"""
from __future__ import annotations

import io

def extraire_texte_document(*, nom_fichier: str, mime_type: str, contenu_bytes: bytes) -> str | None:
    if not contenu_bytes:
        return None
    est_pdf = mime_type == "application/pdf" or contenu_bytes[:5] == b"%PDF-"
    if est_pdf:
        return _texte_pdf(contenu_bytes)
    if mime_type.startswith("text/") or nom_fichier.lower().endswith((".txt", ".csv")):
        texte = contenu_bytes.decode("utf-8", errors="ignore").strip()
        return texte or None
    return None

def _texte_pdf(contenu_bytes: bytes) -> str | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        lecteur = PdfReader(io.BytesIO(contenu_bytes))
        pages = [(page.extract_text() or "") for page in lecteur.pages]
    except Exception:
        return None
    texte = "\n".join(pages).strip()
    # Moins de 20 caracteres : PDF scanne sans couche texte, pas exploitable.
    return texte if len(texte) >= 20 else None
