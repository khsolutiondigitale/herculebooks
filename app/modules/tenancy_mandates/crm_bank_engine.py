from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.accounting_ledger import (
    LigneEcritureInput,
    MoteurEcrituresComptables,
)

QUANT_CENT = Decimal("0.01")


@dataclass(frozen=True)
class DocumentCommercialCandidat:
    id: UUID
    tiers_id: UUID
    type_document: str
    numero_document: str
    montant_ttc: Decimal
    date_emission: date
    compte_tiers_pcg: str
    raison_sociale: str
    statut: str


@dataclass(frozen=True)
class MouvementBancaireCandidat:
    id: UUID
    reference_externe: str
    date_operation: date
    libelle_banque: str
    montant: Decimal
    sens: str  # CREDIT | DEBIT
    compte_banque_pcg: str = "512000"


@dataclass(frozen=True)
class ResultatRapprochement:
    mouvement_id: UUID
    document_commercial_id: UUID | None
    statut_rapprochement: str
    score_confiance_ia: Decimal
    ecriture_reglement_id: UUID | None
    motif: str


class MoteurCRMBanqueIA:
    """Comptabilise les documents commerciaux et rapproche les mouvements bancaires 512."""

    def __init__(
        self,
        *,
        conn: Any,
        moteur_compta: MoteurEcrituresComptables,
        seuil_auto_rapprochement: Decimal = Decimal("0.850"),
    ) -> None:
        self.conn = conn
        self.moteur_compta = moteur_compta
        self.seuil_auto_rapprochement = seuil_auto_rapprochement


    def verifier_fusible_cabinet(
        self,
        *,
        organization_id: UUID,
        periode_reglement: str | None = None,
        exiger_visa_cabinet: bool = False,
    ) -> dict[str, Any]:
        etat: dict[str, Any] = {
            "organization_id": str(organization_id),
            "periode_reglement": periode_reglement,
            "periode_verrouillee": False,
            "mandat_actif": False,
            "cabinet_id": None,
        }
        def _fetch_one_safe(sql: str, params: tuple[Any, ...]) -> Any:
            try:
                cur = self.conn.execute(sql, params)
            except Exception:
                return None
            fetchone = getattr(cur, "fetchone", None)
            if not callable(fetchone):
                return None
            try:
                return fetchone()
            except Exception:
                return None

        if periode_reglement:
            row_p = _fetch_one_safe(
                """
                SELECT statut
                FROM periodes_comptables
                WHERE organization_id = %s AND periode = %s
                """,
                (organization_id, periode_reglement),
            )
            if row_p and str(row_p[0]).upper() in {"CLOTUREE", "VERROUILLEE"}:
                etat["periode_verrouillee"] = True
                raise ValueError(f"Periode comptable verrouillee : {periode_reglement}")

        row_m = _fetch_one_safe(
            """
            SELECT cabinet_id, statut_mandat, niveau_acces
            FROM mandats_cabinet
            WHERE organization_id = %s AND statut_mandat = 'ACTIF'
            ORDER BY date_activation DESC NULLS LAST, date_creation DESC
            LIMIT 1
            """,
            (organization_id,),
        )
        if row_m:
            etat["mandat_actif"] = True
            etat["cabinet_id"] = str(row_m[0])
            etat["niveau_acces"] = row_m[2]
        elif exiger_visa_cabinet:
            raise PermissionError(
                f"Fusible cabinet actif : aucun mandat ACTIF pour l'organisation {organization_id}"
            )
        return etat

    def comptabiliser_document(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        document_id: UUID,
        compte_produit_ou_charge: str = "706000",
        compte_tva: str = "445710",
        exiger_visa_cabinet: bool = False,
    ) -> UUID:
        self.verifier_fusible_cabinet(
            organization_id=organization_id,
            exiger_visa_cabinet=exiger_visa_cabinet,
        )
        row = self.conn.execute(
            """
            SELECT d.id, d.tiers_id, d.type_document, d.numero_document, d.date_emission,
                   d.periode_comptable, d.statut, d.montant_ht, d.montant_tva, d.montant_ttc,
                   t.compte_pcg_rattache, t.raison_sociale
            FROM documents_commerciaux d
            JOIN tiers_commerciaux t ON t.id = d.tiers_id
            WHERE d.organization_id = %s AND d.id = %s
            """,
            (str(organization_id), str(document_id)),
        ).fetchone()
        if not row:
            raise LookupError(f"Document commercial introuvable : {document_id}")

        type_doc = str(row[2])
        if type_doc not in {"FACTURE", "AVOIR"}:
            raise ValueError(f"Seuls FACTURE et AVOIR sont comptabilisables (reçu {type_doc}).")

        numero = str(row[3])
        date_doc: date = row[4]
        periode = str(row[5])
        ht = Decimal(str(row[7])).quantize(QUANT_CENT)
        tva = Decimal(str(row[8])).quantize(QUANT_CENT)
        ttc = Decimal(str(row[9])).quantize(QUANT_CENT)
        compte_tiers = str(row[10])
        tiers_nom = str(row[11])

        est_avoir = type_doc == "AVOIR"
        journal = "VE" if compte_tiers.startswith("411") else "AC"

        lignes: list[LigneEcritureInput] = []
        if journal == "VE":
            if not est_avoir:
                lignes.append(LigneEcritureInput(compte_pcg=compte_tiers, debit=ttc, credit=Decimal("0.00"), libelle_ligne=tiers_nom))
                lignes.append(LigneEcritureInput(compte_pcg=compte_produit_ou_charge, debit=Decimal("0.00"), credit=ht, libelle_ligne=numero))
                if tva > 0:
                    lignes.append(LigneEcritureInput(compte_pcg=compte_tva, debit=Decimal("0.00"), credit=tva, libelle_ligne="TVA collectée"))
            else:
                lignes.append(LigneEcritureInput(compte_pcg=compte_produit_ou_charge, debit=ht, credit=Decimal("0.00"), libelle_ligne=numero))
                if tva > 0:
                    lignes.append(LigneEcritureInput(compte_pcg=compte_tva, debit=tva, credit=Decimal("0.00"), libelle_ligne="TVA avoir"))
                lignes.append(LigneEcritureInput(compte_pcg=compte_tiers, debit=Decimal("0.00"), credit=ttc, libelle_ligne=tiers_nom))
        else:
            compte_charge = compte_produit_ou_charge if not compte_produit_ou_charge.startswith("7") else "606400"
            compte_tva_ac = compte_tva if compte_tva.startswith("4456") else "445660"
            if not est_avoir:
                lignes.append(LigneEcritureInput(compte_pcg=compte_charge, debit=ht, credit=Decimal("0.00"), libelle_ligne=numero))
                if tva > 0:
                    lignes.append(LigneEcritureInput(compte_pcg=compte_tva_ac, debit=tva, credit=Decimal("0.00"), libelle_ligne="TVA déductible"))
                lignes.append(LigneEcritureInput(compte_pcg=compte_tiers, debit=Decimal("0.00"), credit=ttc, libelle_ligne=tiers_nom))
            else:
                lignes.append(LigneEcritureInput(compte_pcg=compte_tiers, debit=ttc, credit=Decimal("0.00"), libelle_ligne=tiers_nom))
                lignes.append(LigneEcritureInput(compte_pcg=compte_charge, debit=Decimal("0.00"), credit=ht, libelle_ligne=numero))
                if tva > 0:
                    lignes.append(LigneEcritureInput(compte_pcg=compte_tva_ac, debit=Decimal("0.00"), credit=tva, libelle_ligne="TVA avoir"))

        ecriture = self.moteur_compta.creer_ecriture(
            organization_id=organization_id,
            acteur_id=acteur_id,
            journal_code=journal,
            periode=periode,
            date_ecriture=date_doc,
            libelle=f"[CRM] {type_doc} {numero} - {tiers_nom}"[:255],
            lignes=lignes,
            piece_ref=numero[:128],
        )

        self.conn.execute(
            """
            UPDATE documents_commerciaux
            SET statut = 'COMPTABILISE', ecriture_comptable_id = %s
            WHERE id = %s AND organization_id = %s
            """,
            (str(ecriture.id), str(document_id), str(organization_id)),
        )
        return ecriture.id

    def scorer_candidat(
        self,
        *,
        mouvement: MouvementBancaireCandidat,
        document: DocumentCommercialCandidat,
    ) -> tuple[Decimal, str]:
        sens_attendu = "CREDIT" if document.compte_tiers_pcg.startswith("411") else "DEBIT"
        if document.type_document == "AVOIR":
            sens_attendu = "DEBIT" if sens_attendu == "CREDIT" else "CREDIT"

        if mouvement.sens != sens_attendu:
            return Decimal("0.000"), "SENS_INCOMPATIBLE"

        score = Decimal("0.000")
        motifs: list[str] = []

        ecart_montant = abs(mouvement.montant.quantize(QUANT_CENT) - document.montant_ttc.quantize(QUANT_CENT))
        if ecart_montant == Decimal("0.00"):
            score += Decimal("0.550")
            motifs.append("MONTANT_EXACT")
        elif ecart_montant <= Decimal("0.05"):
            score += Decimal("0.400")
            motifs.append("MONTANT_PROCHE")
        else:
            return Decimal("0.100"), "ECART_MONTANT"

        num_clean = re.sub(r"[^A-Z0-9]", "", document.numero_document.upper())
        lib_clean = re.sub(r"[^A-Z0-9]", "", mouvement.libelle_banque.upper())
        ref_clean = re.sub(r"[^A-Z0-9]", "", mouvement.reference_externe.upper())
        if num_clean and (num_clean in lib_clean or num_clean in ref_clean):
            score += Decimal("0.250")
            motifs.append("REF_MATCH")

        tiers_tokens = [t for t in re.split(r"\W+", document.raison_sociale.upper()) if len(t) >= 4]
        if any(tok in mouvement.libelle_banque.upper() for tok in tiers_tokens):
            score += Decimal("0.100")
            motifs.append("TIERS_MATCH")

        ecart_jours = abs((mouvement.date_operation - document.date_emission).days)
        if ecart_jours <= 45:
            score += Decimal("0.090")
            motifs.append("DATE_COHERENTE")

        score = min(score, Decimal("0.990")).quantize(Decimal("0.001"))
        return score, "+".join(motifs) if motifs else "PARTIEL"

    def rapprocher_mouvement(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        periode_reglement: str,
        mouvement: MouvementBancaireCandidat,
        candidats: list[DocumentCommercialCandidat],
    ) -> ResultatRapprochement:
        self.verifier_fusible_cabinet(organization_id=organization_id, periode_reglement=periode_reglement)
        meilleur_doc: DocumentCommercialCandidat | None = None
        meilleur_score = Decimal("0.000")
        meilleur_motif = "AUCUN_CANDIDAT"

        for doc in candidats:
            if doc.statut not in {"EMIS", "COMPTABILISE"}:
                continue
            score, motif = self.scorer_candidat(mouvement=mouvement, document=doc)
            if score > meilleur_score:
                meilleur_score = score
                meilleur_doc = doc
                meilleur_motif = motif

        ecriture_reg_id: UUID | None = None
        statut = "ECART_A_VERIFIER"

        if meilleur_doc is not None and meilleur_score >= self.seuil_auto_rapprochement:
            montant = mouvement.montant.quantize(QUANT_CENT)
            if mouvement.sens == "CREDIT":
                lignes = [
                    LigneEcritureInput(
                        compte_pcg=mouvement.compte_banque_pcg,
                        debit=montant,
                        credit=Decimal("0.00"),
                        libelle_ligne=mouvement.libelle_banque[:120],
                    ),
                    LigneEcritureInput(
                        compte_pcg=meilleur_doc.compte_tiers_pcg,
                        debit=Decimal("0.00"),
                        credit=montant,
                        libelle_ligne=f"Règlement {meilleur_doc.numero_document}",
                    ),
                ]
            else:
                lignes = [
                    LigneEcritureInput(
                        compte_pcg=meilleur_doc.compte_tiers_pcg,
                        debit=montant,
                        credit=Decimal("0.00"),
                        libelle_ligne=f"Règlement {meilleur_doc.numero_document}",
                    ),
                    LigneEcritureInput(
                        compte_pcg=mouvement.compte_banque_pcg,
                        debit=Decimal("0.00"),
                        credit=montant,
                        libelle_ligne=mouvement.libelle_banque[:120],
                    ),
                ]

            ec = self.moteur_compta.creer_ecriture(
                organization_id=organization_id,
                acteur_id=acteur_id,
                journal_code="BQ",
                periode=periode_reglement,
                date_ecriture=mouvement.date_operation,
                libelle=f"[BANQUE IA] {mouvement.reference_externe} -> {meilleur_doc.numero_document}"[:255],
                lignes=lignes,
                piece_ref=mouvement.reference_externe[:128],
            )
            ecriture_reg_id = ec.id
            statut = "RAPPROCHE_AUTO_IA"

            self.conn.execute(
                """
                UPDATE documents_commerciaux
                SET statut = 'PAYE'
                WHERE id = %s AND organization_id = %s
                """,
                (str(meilleur_doc.id), str(organization_id)),
            )

        self.conn.execute(
            """
            UPDATE mouvements_bancaires
            SET statut_rapprochement = %s,
                score_confiance_ia = %s,
                document_commercial_id = %s,
                ecriture_reglement_id = %s
            WHERE id = %s AND organization_id = %s
            """,
            (
                statut,
                meilleur_score,
                str(meilleur_doc.id) if meilleur_doc and statut == "RAPPROCHE_AUTO_IA" else None,
                str(ecriture_reg_id) if ecriture_reg_id else None,
                str(mouvement.id),
                str(organization_id),
            ),
        )

        return ResultatRapprochement(
            mouvement_id=mouvement.id,
            document_commercial_id=meilleur_doc.id if meilleur_doc and statut == "RAPPROCHE_AUTO_IA" else None,
            statut_rapprochement=statut,
            score_confiance_ia=meilleur_score,
            ecriture_reglement_id=ecriture_reg_id,
            motif=meilleur_motif,
        )
