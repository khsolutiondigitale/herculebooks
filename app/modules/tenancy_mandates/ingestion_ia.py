from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.accounting_ledger import (
    LigneEcritureInput,
    MoteurEcrituresComptables,
)
from app.integrations.entreprise.recherche_gouv import ClientRechercheEntreprises
from app.modules.tenancy_mandates.extraction_texte import extraire_texte_document

QUANT_CENT = Decimal("0.01")

TAUX_TVA_CONNUS = (Decimal("0"), Decimal("2.10"), Decimal("5.50"),
                   Decimal("10.00"), Decimal("20.00"))

def compte_tva_ventile(compte_tva: str, taux: Decimal) -> str:
    """445660 + 20% -> 44566200 ; 445710 + 5,5% -> 44571055."""
    return compte_tva[:5] + f"{int(taux * 10):03d}"

def construire_lignes_ventilees(*, journal, est_avoir, ht, tva_val, ttc,
                                compte_charge, compte_tva, compte_tiers,
                                nom_tiers, nom_fichier, lignes_tva):
    """Ventile charge/produit et TVA par taux si le detail est coherent."""
    segments = []
    if lignes_tva:
        try:
            detail = [(Decimal(str(l["base_ht"])), Decimal(str(l["montant_tva"])),
                       Decimal(str(l["taux"]))) for l in lignes_tva]
        except Exception:
            detail = []
        if (detail
                and sum(d[0] for d in detail) == ht
                and sum(d[1] for d in detail) == tva_val):
            segments = detail
    if not segments:
        segments = [(ht, tva_val, None)]

    charge_au_debit = (journal == "AC") != est_avoir
    zero = Decimal("0.00")
    lignes = []
    ligne_tiers = LigneEcritureInput(
        compte_pcg=compte_tiers,
        debit=zero if charge_au_debit else ttc,
        credit=ttc if charge_au_debit else zero,
        libelle_ligne=nom_tiers)
    if not charge_au_debit:
        lignes.append(ligne_tiers)
    for base, tva_ligne, taux in segments:
        suffixe = f" {taux.normalize():f}%" if taux is not None else ""
        lignes.append(LigneEcritureInput(
            compte_pcg=compte_charge,
            debit=base if charge_au_debit else zero,
            credit=zero if charge_au_debit else base,
            libelle_ligne=f"{nom_fichier}{suffixe}"))
        if tva_ligne > 0:
            lignes.append(LigneEcritureInput(
                compte_pcg=(compte_tva_ventile(compte_tva, taux)
                            if taux is not None else compte_tva),
                debit=tva_ligne if charge_au_debit else zero,
                credit=zero if charge_au_debit else tva_ligne,
                libelle_ligne=f"TVA{suffixe}"))
    if charge_au_debit:
        lignes.append(ligne_tiers)
    return lignes



class ExtracteurDocumentIA(Protocol):
    """Adaptateur IA/OCR (remplaÃ§able par Vision/LLM ou mock dÃ©terministe en test)."""

    def extraire(
        self,
        *,
        nom_fichier: str,
        mime_type: str,
        contenu_bytes: bytes,
        texte_ocr: str | None = None,
    ) -> dict[str, Any]: ...


@dataclass
class ExtracteurHeuristiqueIA:
    """Extracteur dÃ©terministe + rÃ¨gles comptables (fallback sans appel rÃ©seau)."""

    def extraire(
        self,
        *,
        nom_fichier: str,
        mime_type: str,
        contenu_bytes: bytes,
        texte_ocr: str | None = None,
    ) -> dict[str, Any]:
        # Le document prime : texte_ocr peut etre un simple contexte
        # (sujet/corps de mail) sans les montants de la piece.
        texte_document = extraire_texte_document(
            nom_fichier=nom_fichier,
            mime_type=mime_type,
            contenu_bytes=contenu_bytes,
        )
        texte = "\n".join(
            t for t in (texte_document, (texte_ocr or "").strip()) if t
        )

        upper = f"{nom_fichier} {texte}".upper()
        if "AVOIR" in upper or "CREDIT NOTE" in upper:
            type_doc = "AVOIR"
            journal = "AC" if "FOURNISSEUR" in upper or "ACHAT" in upper else "VE"
        elif "BON DE COMMANDE" in upper or "BC-" in upper or "PO-" in upper:
            type_doc = "BON_COMMANDE"
            journal = "OD"
        elif "TICKET" in upper or "CB " in upper:
            type_doc = "TICKET"
            journal = "AC"
        elif "FACTURE" in upper or "INV" in upper or "FAC-" in upper:
            type_doc = "FACTURE_ACHAT"
            journal = "AC"
        else:
            type_doc = "INCONNU"
            journal = "OD"

        siret = None
        for candidat in re.findall(r"\b(\d{3}[ ]?\d{3}[ ]?\d{3}[ ]?\d{5})\b", texte):
            chiffres = candidat.replace(" ", "")
            total = 0
            for i, c in enumerate(reversed(chiffres)):
                d = int(c)
                if i % 2 == 1:
                    d = d * 2 - 9 if d * 2 > 9 else d * 2
                total += d
            if total % 10 == 0:
                siret = chiffres
                break
        siren_match = re.search(
            r"(?<![A-Z0-9])FR[ ]?\d{2}[ ]?(\d{3}[ ]?\d{3}[ ]?\d{3})(?!\d)", texte
        )
        siren = (
            siren_match.group(1).replace(" ", "")
            if siren_match
            else (siret[:9] if siret else None)
        )

        date_doc = self._extraire_date(texte) or date.today().isoformat()

        montant = (
            r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+[.,]\d{2}"
            r"|\d+[.,]\d{2}"
            r"|\d+(?=\s*(?:\u20ac|EUR)))"
        )
        ttc = self._extraire_montant(
            texte, r"(?:TTC|TOTAL(?!\s*(?:HT|TVA)))\b[^0-9]{0,15}?" + montant + r"(?!\d)(?!\s*%)"
        )
        tva = self._extraire_montant(
            texte,
            r"(?:TVA|VAT)(?:\s*\(?\d+(?:[.,]\d+)?\s*%\)?)?[^0-9]{0,10}?" + montant + r"(?!\d)(?!\s*%)",
        )
        ht = self._extraire_montant(
            texte, r"(?:HT|NET)\b[^0-9]{0,15}?" + montant + r"(?!\d)(?!\s*%)"
        )

        # Tableau TVA aplati par l'extraction PDF : "code base taux montant"
        # ex. "1 282,59 20,00 56,52" (le 1 est le code taux, pas un millier).
        # Prioritaire sur les regex generiques, somme les lignes (multi-taux).
        _m = r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})*,\d{2}|\d+,\d{2})"
        lignes_tva_detail: list[dict] = []
        lignes_tva = re.findall(
            r"(?m)(?:^|[ \t])\d[ \t]+" + _m + r"[ \t]+(\d{1,2},\d{2})[ \t]+" + _m + r"[ \t]*$",
            texte,
        )
        if lignes_tva:
            def _dec(s: str) -> Decimal:
                return Decimal(re.sub(r"[ \u00a0\u202f]", "", s).replace(",", "."))
            base_tot = Decimal("0.00")
            tva_tot = Decimal("0.00")
            tableau_valide = True
            for base_s, taux_s, tva_s in lignes_tva:
                base, taux, tva_ligne = _dec(base_s), _dec(taux_s), _dec(tva_s)
                if taux not in {Decimal("0"), Decimal("2.10"), Decimal("5.50"),
                                Decimal("10.00"), Decimal("20.00")}:
                    tableau_valide = False
                    break
                if abs(base * taux / Decimal("100") - tva_ligne) > Decimal("0.02"):
                    tableau_valide = False
                    break
                base_tot += base
                tva_tot += tva_ligne
            if tableau_valide:
                ht = base_tot.quantize(QUANT_CENT)
                tva = tva_tot.quantize(QUANT_CENT)
                lignes_tva_detail = [
                    {"taux": f"{_dec(t):.2f}", "base_ht": f"{_dec(b):.2f}",
                     "montant_tva": f"{_dec(m):.2f}"}
                    for b, t, m in lignes_tva
                ]

        if ttc is not None and ht is None and tva is not None:
            ht = (ttc - tva).quantize(QUANT_CENT)
        if ht is not None and ttc is None and tva is not None:
            ttc = (ht + tva).quantize(QUANT_CENT)
        if ttc is not None and ht is None and tva is None:
            ht = (ttc / Decimal("1.20")).quantize(QUANT_CENT)
            tva = (ttc - ht).quantize(QUANT_CENT)

        # Coherence comptable : HT + TVA doit egaler TTC.
        montants_incoherents = False
        if ttc is not None and ttc > 0 and ht is not None and tva is not None:
            if ht < 0 or tva < 0 or tva >= ttc or abs(ht + tva - ttc) > Decimal("0.02"):
                montants_incoherents = True
                ht = (ttc / Decimal("1.20")).quantize(QUANT_CENT)
                tva = (ttc - ht).quantize(QUANT_CENT)

        # Comptes PCG suggÃ©rÃ©s
        if "CARBURANT" in upper or "ESSENCE" in upper or "GAZOLE" in upper:
            compte_charge = "606120"
        elif any(m in upper for m in ("VITRAGE", "PARE-BRISE", "PIECE", "GLASS", "AUTOMOTIVE")):
            compte_charge = "607000"
        elif "LOGICIEL" in upper or "SAAS" in upper or "CLOUD" in upper:
            compte_charge = "651000"
        else:
            compte_charge = "606400"

        compte_tva = "445660" if journal == "AC" else "445710"
        compte_tiers = "401000" if journal == "AC" else "411000"

        score = Decimal("0.50")
        if type_doc != "INCONNU":
            score += Decimal("0.15")
        if ttc is not None and ttc > 0:
            score += Decimal("0.15")
        if siret is not None or siren is not None:
            score += Decimal("0.10")
        if montants_incoherents:
            score -= Decimal("0.10")
        if mime_type in {"application/pdf", "image/jpeg", "image/png", "image/webp"}:
            score += Decimal("0.05")
        confiance = min(score, Decimal("0.990")).quantize(Decimal("0.001"))

        if not lignes_tva_detail and ht is not None and ht > 0 and tva is not None:
            taux_deduit = min(TAUX_TVA_CONNUS,
                              key=lambda t: abs(ht * t / Decimal("100") - tva))
            if abs(ht * taux_deduit / Decimal("100") - tva) <= Decimal("0.02"):
                lignes_tva_detail = [{"taux": f"{taux_deduit:.2f}",
                                      "base_ht": f"{ht:.2f}",
                                      "montant_tva": f"{tva:.2f}"}]

        return {
            "type_document": type_doc,
            "journal_suggere": journal,
            "fournisseur_nom": self._extraire_fournisseur(texte) or nom_fichier,
            "fournisseur_siret": siret,
            "fournisseur_siren": siren,
            "montants_incoherents": montants_incoherents,
            "date_document": date_doc,
            "montant_ht": f"{ht:.2f}" if ht is not None else None,
            "montant_tva": f"{tva:.2f}" if tva is not None else None,
            "montant_ttc": f"{ttc:.2f}" if ttc is not None else None,
            "lignes_tva": lignes_tva_detail,
            "compte_charge_pcg": compte_charge,
            "compte_tva_pcg": compte_tva,
            "compte_tiers_pcg": compte_tiers,
            "confiance_ia": str(confiance),
            "texte_extrait": texte[:1000],
        }

    @staticmethod
    def _extraire_montant(texte: str, motif: str) -> Decimal | None:
        m = re.search(motif, texte, flags=re.IGNORECASE)
        if not m:
            return None
        raw = re.sub(r"[ \u00a0\u202f]", "", m.group(1)).replace(",", ".")
        try:
            val = Decimal(raw).quantize(QUANT_CENT)
            return val if val >= 0 else None
        except InvalidOperation:
            return None

    @staticmethod
    def _extraire_date(texte: str) -> str | None:
        m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", texte)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        m = re.search(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](20\d{2})\b", texte)
        if m:
            jour, mois, annee = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                return date(annee, mois, jour).isoformat()
            except ValueError:
                return None
        mois_fr = {
            "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
            "juin": 6, "juillet": 7, "aout": 8, "septembre": 9,
            "octobre": 10, "novembre": 11, "decembre": 12,
        }
        texte_sans_accents = (
            texte.lower()
            .replace("\u00e9", "e").replace("\u00e8", "e")
            .replace("\u00fb", "u").replace("\u00e0", "a")
        )
        m = re.search(
            r"\b(\d{1,2})\s+(" + "|".join(mois_fr) + r")\s+(20\d{2})\b",
            texte_sans_accents,
        )
        if m:
            try:
                return date(int(m.group(3)), mois_fr[m.group(2)], int(m.group(1))).isoformat()
            except ValueError:
                return None
        return None

    @staticmethod
    def _extraire_fournisseur(texte: str) -> str | None:
        for ligne in texte.splitlines():
            s = ligne.strip()
            if len(s) >= 3 and not s.lower().startswith(("facture", "ttc", "ht", "tva", "date")):
                return s[:120]
        return None


@dataclass
class ResultatIngestion:
    piece_id: UUID
    sha256_hash: str
    statut_traitement: str
    confiance_ia: Decimal
    ecriture_brouillard_id: UUID | None
    anomalies: list[str]
    deja_existante: bool = False


class PipelineIngestionIA:
    """Orchestre dÃ©dup SHA-256, stockage, extraction IA et crÃ©ation auto d'Ã©criture brouillard."""

    def __init__(
        self,
        *,
        conn: Any,
        moteur_compta: MoteurEcrituresComptables,
        stockage_dir: Path,
        extracteur: ExtracteurDocumentIA | None = None,
        client_entreprises: ClientRechercheEntreprises | None = None,
        seuil_auto_brouillard: Decimal = Decimal("0.850"),
    ) -> None:
        self.conn = conn
        self.moteur_compta = moteur_compta
        self.stockage_dir = Path(stockage_dir)
        self.extracteur = extracteur or ExtracteurHeuristiqueIA()
        self.client_entreprises = client_entreprises or ClientRechercheEntreprises(timeout_secondes=3.0)
        self.seuil_auto_brouillard = seuil_auto_brouillard

    def ingerere_piece(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        source_type: str,
        nom_fichier: str,
        mime_type: str,
        contenu_bytes: bytes,
        periode_cible: str,
        source_ref: str | None = None,
        texte_ocr: str | None = None,
        auto_creer_brouillard: bool = True,
    ) -> ResultatIngestion:
        if source_type not in {"UPLOAD_PHOTO", "SCAN_PDF", "MAIL_IMAP",
                               "MAIL_GMAIL", "CRM_DOC"}:
            raise ValueError(f"SOURCE_TYPE_INCONNU:{source_type}")
        sha = hashlib.sha256(contenu_bytes).hexdigest()

        existant = self.conn.execute(
            """
            SELECT id, statut_traitement, confiance_ia, ecriture_brouillard_id, anomalies_json
            FROM pieces_justificatives
            WHERE organization_id = %s AND sha256_hash = %s
            """,
            (str(organization_id), sha),
        ).fetchone()
        if existant:
            anomalies = existant[4] if isinstance(existant[4], list) else json.loads(existant[4] or "[]")
            return ResultatIngestion(
                piece_id=UUID(str(existant[0])),
                sha256_hash=sha,
                statut_traitement="DOUBLON_IGNORE",
                confiance_ia=Decimal(str(existant[2])),
                ecriture_brouillard_id=UUID(str(existant[3])) if existant[3] else None,
                anomalies=anomalies + ["DOUBLON_SHA256"],
                deja_existante=True,
            )

        dossier_org = self.stockage_dir / str(organization_id)
        dossier_org.mkdir(parents=True, exist_ok=True)
        piece_id = uuid4()
        chemin_fichier = dossier_org / f"{piece_id}_{Path(nom_fichier).name}"
        chemin_fichier.write_bytes(contenu_bytes)

        extraction = self.extracteur.extraire(
            nom_fichier=nom_fichier,
            mime_type=mime_type,
            contenu_bytes=contenu_bytes,
            texte_ocr=texte_ocr,
        )

        confiance = Decimal(str(extraction.get("confiance_ia", "0.000")))
        type_doc = extraction.get("type_document") or "INCONNU"
        if type_doc not in {"FACTURE_ACHAT", "FACTURE_VENTE", "AVOIR",
                            "TICKET", "BON_COMMANDE", "INCONNU"}:
            type_doc = "INCONNU"
        journal = extraction.get("journal_suggere") or "OD"
        date_doc_str = extraction.get("date_document") or date.today().isoformat()
        date_doc = date.fromisoformat(date_doc_str)

        ht = Decimal(str(extraction["montant_ht"])) if extraction.get("montant_ht") else None
        tva = Decimal(str(extraction["montant_tva"])) if extraction.get("montant_tva") else None
        ttc = Decimal(str(extraction["montant_ttc"])) if extraction.get("montant_ttc") else None

        # Resolution du tiers par SIRET/SIREN -> compte 401xxx/411xxx reel
        siret_extrait = extraction.get("fournisseur_siret")
        siren_extrait = extraction.get("fournisseur_siren") or (
            siret_extrait[:9] if siret_extrait else None
        )
        extraction["tiers_reconnu"] = False
        if siren_extrait and journal in {"AC", "VE"}:
            type_attendu = "FOURNISSEUR" if journal == "AC" else "CLIENT"
            tiers_row = self.conn.execute(
                """
                SELECT id, code_tiers, compte_pcg_rattache
                FROM tiers_commerciaux
                WHERE organization_id = %s AND actif
                  AND type_tiers IN (%s, 'MIXTE')
                  AND siret IS NOT NULL
                  AND (siret = %s OR LEFT(siret, 9) = %s)
                ORDER BY (siret = %s) DESC
                LIMIT 1
                """,
                (
                    str(organization_id),
                    type_attendu,
                    siret_extrait,
                    siren_extrait,
                    siret_extrait,
                ),
            ).fetchone()
            if tiers_row:
                extraction["tiers_id"] = str(tiers_row[0])
                extraction["tiers_code"] = tiers_row[1]
                extraction["compte_tiers_pcg"] = tiers_row[2]
                extraction["tiers_reconnu"] = True
            else:
                # Tiers inconnu : enrichissement officiel puis creation auto
                info = (
                    self.client_entreprises.rechercher_par_siret(siret_extrait)
                    if siret_extrait
                    else self.client_entreprises.rechercher_par_siren(siren_extrait)
                )
                if info and info.siren == siren_extrait and info.etat_administratif == "ACTIF":
                    prefixe = "401" if journal == "AC" else "411"
                    code_tiers = ("F" if journal == "AC" else "C") + siren_extrait
                    compte_tiers = prefixe + siren_extrait
                    tiers_id = uuid4()
                    siret_tiers = siret_extrait or (info.siret if len(info.siret) == 14 else None)
                    tiers_cree = self.conn.execute(
                        """
                        INSERT INTO tiers_commerciaux (
                            id, organization_id, type_tiers, code_tiers,
                            raison_sociale, siret, compte_pcg_rattache
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (organization_id, code_tiers) DO UPDATE
                            SET siret = COALESCE(tiers_commerciaux.siret, EXCLUDED.siret)
                        RETURNING id, code_tiers, compte_pcg_rattache
                        """,
                        (
                            str(tiers_id), str(organization_id), type_attendu,
                            code_tiers, info.raison_sociale[:255], siret_tiers,
                            compte_tiers,
                        ),
                    ).fetchone()
                    if tiers_cree:
                        tiers_id, code_tiers, compte_tiers = (
                            tiers_cree[0], tiers_cree[1], tiers_cree[2],
                        )
                    extraction["tiers_id"] = str(tiers_id)
                    extraction["tiers_code"] = code_tiers
                    extraction["tiers_raison_sociale"] = info.raison_sociale
                    extraction["tiers_cree_auto"] = True
                    extraction["compte_tiers_pcg"] = compte_tiers
                    extraction["tiers_reconnu"] = True

        anomalies: list[str] = []
        if journal in {"AC", "VE"} and not siren_extrait:
            anomalies.append("SIREN_MANQUANT")
        elif siren_extrait and journal in {"AC", "VE"} and not extraction["tiers_reconnu"]:
            anomalies.append("TIERS_NON_RECONNU")
        if ttc is None or ttc <= 0:
            anomalies.append("MONTANT_TTC_MANQUANT")
        if ht is not None and tva is not None and ttc is not None:
            if abs((ht + tva) - ttc) > Decimal("0.02"):
                anomalies.append("ECART_HT_TVA_TTC")
        if type_doc in {"INCONNU", "BON_COMMANDE"}:
            anomalies.append("TYPE_DOC_NON_COMPTABILISABLE_AUTO")
        if confiance < self.seuil_auto_brouillard:
            anomalies.append("CONFIANCE_SOUS_SEUIL")

        ecriture_id: UUID | None = None
        statut = "A_REVISER"

        if (
            auto_creer_brouillard
            and not anomalies
            and ht is not None
            and ttc is not None
            and journal in {"AC", "VE"}
        ):
            tva_val = (tva or Decimal("0.00")).quantize(QUANT_CENT)
            compte_charge = extraction.get("compte_charge_pcg") or "606400"
            compte_tva = extraction.get("compte_tva_pcg") or ("445660" if journal == "AC" else "445710")
            compte_tiers = extraction.get("compte_tiers_pcg") or ("401000" if journal == "AC" else "411000")

            est_avoir = type_doc == "AVOIR"
            lignes = construire_lignes_ventilees(
                journal=journal, est_avoir=est_avoir, ht=ht, tva_val=tva_val,
                ttc=ttc, compte_charge=compte_charge, compte_tva=compte_tva,
                compte_tiers=compte_tiers,
                nom_tiers=extraction.get("fournisseur_nom"),
                nom_fichier=nom_fichier,
                lignes_tva=extraction.get("lignes_tva"))

            ecriture = self.moteur_compta.creer_ecriture(
                organization_id=organization_id,
                acteur_id=acteur_id,
                journal_code=journal,
                periode=periode_cible,
                date_ecriture=date_doc,
                libelle=f"[IA] {type_doc} - {extraction.get('fournisseur_nom') or nom_fichier}"[:255],
                lignes=lignes,
                piece_ref=source_ref or nom_fichier[:128],
            )
            ecriture_id = ecriture.id
            statut = "PRE_VALIDE_AUTO"

        self.conn.execute(
            """
            INSERT INTO pieces_justificatives (
                id, organization_id, source_type, source_ref, nom_fichier, mime_type,
                taille_octets, sha256_hash, stockage_chemin, statut_traitement,
                type_document_ia, fournisseur_nom, fournisseur_siret, date_document,
                periode_cible, montant_ht, montant_tva, montant_ttc, journal_suggere,
                compte_charge_pcg, compte_tva_pcg, compte_tiers_pcg, confiance_ia,
                anomalies_json, extraction_brute_json, ecriture_brouillard_id, created_by
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s
            )
            """,
            (
                str(piece_id),
                str(organization_id),
                source_type,
                source_ref,
                nom_fichier,
                mime_type,
                len(contenu_bytes),
                sha,
                str(chemin_fichier),
                statut,
                type_doc,
                extraction.get("fournisseur_nom"),
                extraction.get("fournisseur_siret"),
                date_doc,
                periode_cible,
                ht,
                tva,
                ttc,
                journal,
                extraction.get("compte_charge_pcg"),
                extraction.get("compte_tva_pcg"),
                extraction.get("compte_tiers_pcg"),
                confiance,
                json.dumps(anomalies),
                json.dumps(extraction),
                str(ecriture_id) if ecriture_id else None,
                str(acteur_id),
            ),
        )

        return ResultatIngestion(
            piece_id=piece_id,
            sha256_hash=sha,
            statut_traitement=statut,
            confiance_ia=confiance,
            ecriture_brouillard_id=ecriture_id,
            anomalies=anomalies,
            deja_existante=False,
        )

    def valider_piece(self, *, organization_id: UUID, acteur_id: UUID,
                      piece_id: UUID, corrections: dict | None = None) -> ResultatIngestion:
        corrections = corrections or {}
        row = self.conn.execute(
            """
            SELECT statut_traitement, type_document_ia, fournisseur_nom, date_document,
                   periode_cible, montant_ht, montant_tva, montant_ttc, journal_suggere,
                   compte_charge_pcg, compte_tva_pcg, compte_tiers_pcg, confiance_ia,
                   anomalies_json, extraction_brute_json, ecriture_brouillard_id,
                   sha256_hash, nom_fichier, source_ref
            FROM pieces_justificatives
            WHERE id = %s AND organization_id = %s
            """,
            (str(piece_id), str(organization_id)),
        ).fetchone()
        if row is None:
            raise ValueError("PIECE_INTROUVABLE")
        (statut, type_doc, fournisseur, date_doc, periode, ht, tva, ttc, journal,
         compte_charge, compte_tva, compte_tiers, confiance, anomalies,
         extraction, ecriture_existante, sha, nom_fichier, source_ref) = row
        if ecriture_existante:
            raise ValueError("PIECE_DEJA_COMPTABILISEE")
        if statut not in {"A_REVISER", "RECUE", "BROUILLON_IA"}:
            raise ValueError(f"STATUT_NON_VALIDABLE:{statut}")
        if isinstance(extraction, str):
            extraction = json.loads(extraction or "{}")
        if isinstance(anomalies, str):
            anomalies = json.loads(anomalies or "[]")

        def _dec(cle, actuel):
            v = corrections.get(cle, actuel)
            return Decimal(str(v)) if v is not None else None

        ht_c, tva_c, ttc_c = _dec("montant_ht", ht), _dec("montant_tva", tva), _dec("montant_ttc", ttc)
        if ht_c is None or ttc_c is None:
            raise ValueError("MONTANTS_MANQUANTS")
        journal = corrections.get("journal") or journal or ("VE" if type_doc == "FACTURE_VENTE" else "AC")
        if journal not in {"AC", "VE"}:
            raise ValueError(f"JOURNAL_NON_VALIDABLE:{journal}")
        periode = corrections.get("periode_cible") or periode
        if not periode:
            raise ValueError("PERIODE_MANQUANTE")
        date_doc = corrections.get("date_document") or date_doc
        if isinstance(date_doc, str):
            date_doc = date.fromisoformat(date_doc)
        montants_corriges = any(k in corrections for k in ("montant_ht", "montant_tva", "montant_ttc"))
        lignes_tva = None if montants_corriges else extraction.get("lignes_tva")

        lignes = construire_lignes_ventilees(
            journal=journal, est_avoir=(type_doc == "AVOIR"), ht=ht_c,
            tva_val=(tva_c or Decimal("0.00")).quantize(QUANT_CENT), ttc=ttc_c,
            compte_charge=corrections.get("compte_charge_pcg") or compte_charge or "606400",
            compte_tva=corrections.get("compte_tva_pcg") or compte_tva or ("445660" if journal == "AC" else "445710"),
            compte_tiers=corrections.get("compte_tiers_pcg") or compte_tiers or ("401000" if journal == "AC" else "411000"),
            nom_tiers=fournisseur, nom_fichier=nom_fichier, lignes_tva=lignes_tva)
        ecriture = self.moteur_compta.creer_ecriture(
            organization_id=organization_id, acteur_id=acteur_id, journal_code=journal,
            periode=periode, date_ecriture=date_doc,
            libelle=f"[VALIDE] {type_doc} - {fournisseur or nom_fichier}"[:255],
            lignes=lignes, piece_ref=source_ref or nom_fichier[:128])
        self.conn.execute(
            """
            UPDATE pieces_justificatives
            SET statut_traitement = 'VALIDE_EXPERT', ecriture_brouillard_id = %s,
                montant_ht = %s, montant_tva = %s, montant_ttc = %s,
                journal_suggere = %s, periode_cible = %s, updated_at = NOW()
            WHERE id = %s AND organization_id = %s
            """,
            (str(ecriture.id), ht_c, tva_c, ttc_c, journal, periode,
             str(piece_id), str(organization_id)))
        return ResultatIngestion(
            piece_id=piece_id, sha256_hash=sha, statut_traitement="VALIDE_EXPERT",
            confiance_ia=Decimal(str(confiance)), ecriture_brouillard_id=ecriture.id,
            anomalies=list(anomalies))

    def rejeter_piece(self, *, organization_id: UUID, piece_id: UUID) -> str:
        row = self.conn.execute(
            "SELECT statut_traitement, ecriture_brouillard_id FROM pieces_justificatives "
            "WHERE id = %s AND organization_id = %s",
            (str(piece_id), str(organization_id))).fetchone()
        if row is None:
            raise ValueError("PIECE_INTROUVABLE")
        if row[1]:
            raise ValueError("PIECE_DEJA_COMPTABILISEE")
        self.conn.execute(
            "UPDATE pieces_justificatives SET statut_traitement = 'REJETEE', updated_at = NOW() "
            "WHERE id = %s AND organization_id = %s",
            (str(piece_id), str(organization_id)))
        return "REJETEE"

    STATUTS_VALIDES = {"RECUE", "DOUBLON_IGNORE", "BROUILLON_IA", "A_REVISER",
                       "PRE_VALIDE_AUTO", "VALIDE_EXPERT", "REJETEE", "CONTRE_PASSE"}

    def lister_pieces(self, *, organization_id: UUID, statut: str = "A_REVISER",
                      limite: int = 50) -> list[dict]:
        if statut not in self.STATUTS_VALIDES:
            raise ValueError(f"STATUT_INCONNU:{statut}")
        limite = max(1, min(int(limite), 200))
        cur = self.conn.execute(
            """
            SELECT id, source_type, source_ref, nom_fichier, statut_traitement,
                   type_document_ia, fournisseur_nom, fournisseur_siret, date_document,
                   periode_cible, montant_ht, montant_tva, montant_ttc, devise,
                   journal_suggere, compte_charge_pcg, compte_tva_pcg, compte_tiers_pcg,
                   confiance_ia, anomalies_json, ecriture_brouillard_id, created_at
            FROM pieces_justificatives
            WHERE organization_id = %s AND statut_traitement = %s
            ORDER BY created_at DESC LIMIT %s
            """,
            (str(organization_id), statut, limite))
        colonnes = ["piece_id", "source_type", "source_ref", "nom_fichier",
                    "statut_traitement", "type_document_ia", "fournisseur_nom",
                    "fournisseur_siret", "date_document", "periode_cible",
                    "montant_ht", "montant_tva", "montant_ttc", "devise",
                    "journal_suggere", "compte_charge_pcg", "compte_tva_pcg",
                    "compte_tiers_pcg", "confiance_ia", "anomalies",
                    "ecriture_brouillard_id", "created_at"]
        pieces = []
        for row in cur.fetchall():
            piece = dict(zip(colonnes, row))
            if isinstance(piece["anomalies"], str):
                piece["anomalies"] = json.loads(piece["anomalies"] or "[]")
            pieces.append(piece)
        return pieces
