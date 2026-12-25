from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

JOURNAUX_AUTORISES = {"AC", "VE", "BQ", "OD"}
STATUTS_AUTORISES = {"BROUILLARD", "VALIDEE"}
STATUTS_PERIODE = {"OUVERTE", "CLOTUREE"}
QUANT_CENT = Decimal("0.01")

FEC_COLONNES = (
    "JournalCode",
    "JournalLib",
    "EcritureNum",
    "EcritureDate",
    "CompteNum",
    "CompteLib",
    "CompAuxNum",
    "CompAuxLib",
    "PieceRef",
    "PieceDate",
    "EcritureLib",
    "Debit",
    "Credit",
    "ValidDate",
    "Montantdevise",
    "Idevise",
)

JOURNAUX_LIBELLES = {
    "AC": "Achats",
    "VE": "Ventes",
    "BQ": "Banque",
    "OD": "Opérations diverses",
}


class ComptabiliteError(Exception):
    """Erreur métier comptable."""


class EcritureBloqueeError(ComptabiliteError):
    """Écriture refusée (dossier gelé, période clôturée ou déséquilibre)."""


@dataclass(frozen=True)
class LigneEcritureInput:
    compte_pcg: str
    debit: Decimal = Decimal("0.00")
    credit: Decimal = Decimal("0.00")
    libelle_ligne: str | None = None


@dataclass(frozen=True)
class EcritureComptable:
    id: UUID
    organization_id: UUID
    journal_code: str
    periode: str
    date_ecriture: date
    libelle: str
    piece_ref: str | None
    statut: str
    total_debit: Decimal
    total_credit: Decimal
    lignes: tuple[LigneEcritureInput, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "organization_id": str(self.organization_id),
            "journal_code": self.journal_code,
            "periode": self.periode,
            "date_ecriture": self.date_ecriture.isoformat(),
            "libelle": self.libelle,
            "piece_ref": self.piece_ref,
            "statut": self.statut,
            "total_debit": f"{self.total_debit:.2f}",
            "total_credit": f"{self.total_credit:.2f}",
            "lignes": [
                {
                    "compte_pcg": l.compte_pcg,
                    "debit": f"{l.debit:.2f}",
                    "credit": f"{l.credit:.2f}",
                    "libelle_ligne": l.libelle_ligne,
                }
                for l in self.lignes
            ],
        }


def verifier_equilibre_lignes(lignes: list[LigneEcritureInput]) -> tuple[Decimal, Decimal]:
    if len(lignes) < 2:
        raise ValueError("Une écriture comptable exige au moins 2 lignes.")

    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")

    for ligne in lignes:
        compte = ligne.compte_pcg.strip()
        if not compte or not compte.isdigit():
            raise ValueError(f"Compte PCG invalide : {ligne.compte_pcg!r}.")
        debit = ligne.debit.quantize(QUANT_CENT)
        credit = ligne.credit.quantize(QUANT_CENT)
        if debit < 0 or credit < 0:
            raise ValueError("Débit et crédit doivent être positifs ou nuls.")
        if (debit > 0 and credit > 0) or (debit == 0 and credit == 0):
            raise ValueError("Chaque ligne doit avoir soit un débit > 0, soit un crédit > 0.")
        total_debit += debit
        total_credit += credit

    if total_debit != total_credit:
        raise EcritureBloqueeError(
            f"Écriture déséquilibrée : débit={total_debit:.2f} != crédit={total_credit:.2f}."
        )
    return total_debit, total_credit


def _enregistrer_audit(
    audit_target: Any,
    *,
    organization_id: UUID,
    acteur_id: UUID,
    action: str,
    details: dict[str, Any],
) -> None:
    if audit_target is None:
        return
    if hasattr(audit_target, "enregistrer"):
        audit_target.enregistrer(
            organization_id=organization_id,
            acteur_id=acteur_id,
            action=action,
            details=details,
        )
        return
    if hasattr(audit_target, "record"):
        audit_target.record(
            organization_id=organization_id,
            actor_id=acteur_id,
            action=action,
            payload=details,
        )
        return
    journal = getattr(audit_target, "journal", None)
    if journal is not None and hasattr(journal, "append"):
        journal.append(
            organization_id=organization_id,
            actor_id=acteur_id,
            action=action,
            details=details,
        )


def _fmt_fec_decimal(val: Decimal) -> str:
    return f"{val.quantize(QUANT_CENT):.2f}".replace(".", ",")


class MoteurEcrituresComptables:
    def __init__(
        self,
        *,
        conn: Any,
        service: Any,
        postgres_audit: Any | None = None,
    ) -> None:
        self.conn = conn
        self.service = service
        self.postgres_audit = postgres_audit

    def _verifier_dossier_modifiable(self, organization_id: UUID) -> None:
        org = self.service.repository.get_organisation(organization_id)
        if org is None:
            raise LookupError("Organisation introuvable.")
        statut_dossier = getattr(org, "statut_dossier", "actif")
        if statut_dossier in {"lecture_gel_ecriture", "gele", "cloture"}:
            raise EcritureBloqueeError(
                f"Écriture bloquée : dossier en statut {statut_dossier!r}."
            )

    def _verifier_periode_ouverte(self, organization_id: UUID, periode: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT statut
                FROM periodes_comptables
                WHERE organization_id = %s AND periode = %s
                """,
                (str(organization_id), periode.strip()),
            )
            row = cur.fetchone()
        if row is not None and row[0] == "CLOTUREE":
            raise EcritureBloqueeError(
                f"Période {periode!r} clôturée : opération comptable interdite."
            )

    def statut_periode(self, *, organization_id: UUID, periode: str) -> dict[str, Any]:
        self._verifier_dossier_modifiable(organization_id)
        per = periode.strip()
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT statut, cloturee_par, cloturee_at
                FROM periodes_comptables
                WHERE organization_id = %s AND periode = %s
                """,
                (str(organization_id), per),
            )
            row = cur.fetchone()
        if row is None:
            return {
                "organization_id": str(organization_id),
                "periode": per,
                "statut": "OUVERTE",
                "cloturee_par": None,
                "cloturee_at": None,
            }
        return {
            "organization_id": str(organization_id),
            "periode": per,
            "statut": row[0],
            "cloturee_par": str(row[1]) if row[1] is not None else None,
            "cloturee_at": row[2].isoformat() if row[2] is not None else None,
        }

    def cloturer_periode(
        self,
        *,
        organization_id: UUID,
        periode: str,
        acteur_id: UUID,
    ) -> dict[str, Any]:
        self._verifier_dossier_modifiable(organization_id)
        per = periode.strip()

        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT statut
                FROM periodes_comptables
                WHERE organization_id = %s AND periode = %s
                """,
                (str(organization_id), per),
            )
            etat = cur.fetchone()
            if etat is not None and etat[0] == "CLOTUREE":
                raise EcritureBloqueeError(f"Période {per!r} déjà clôturée.")

            cur.execute(
                """
                SELECT COUNT(*)
                FROM ecritures_comptables
                WHERE organization_id = %s AND periode = %s AND statut = 'BROUILLARD'
                """,
                (str(organization_id), per),
            )
            nb_brouillons = int(cur.fetchone()[0])
            if nb_brouillons > 0:
                raise EcritureBloqueeError(
                    f"Clôture refusée : {nb_brouillons} écriture(s) en BROUILLARD sur {per!r}."
                )

            cur.execute(
                """
                INSERT INTO periodes_comptables (
                    organization_id, periode, statut, cloturee_par, cloturee_at
                )
                VALUES (%s, %s, 'CLOTUREE', %s, NOW())
                ON CONFLICT (organization_id, periode)
                DO UPDATE SET
                    statut = 'CLOTUREE',
                    cloturee_par = EXCLUDED.cloturee_par,
                    cloturee_at = NOW()
                RETURNING statut, cloturee_par, cloturee_at
                """,
                (str(organization_id), per, str(acteur_id)),
            )
            row = cur.fetchone()

        _enregistrer_audit(
            self.postgres_audit,
            organization_id=organization_id,
            acteur_id=acteur_id,
            action="COMPTA_PERIODE_CLOTUREE",
            details={"periode": per},
        )

        return {
            "organization_id": str(organization_id),
            "periode": per,
            "statut": row[0],
            "cloturee_par": str(row[1]) if row[1] is not None else None,
            "cloturee_at": row[2].isoformat() if row[2] is not None else None,
        }

    def creer_ecriture(
        self,
        *,
        organization_id: UUID,
        acteur_id: UUID,
        journal_code: str,
        periode: str,
        date_ecriture: date,
        libelle: str,
        lignes: list[LigneEcritureInput],
        piece_ref: str | None = None,
    ) -> EcritureComptable:
        journal = journal_code.strip().upper()
        if journal not in JOURNAUX_AUTORISES:
            raise ValueError(f"Journal invalide : {journal_code!r}.")
        self._verifier_dossier_modifiable(organization_id)
        self._verifier_periode_ouverte(organization_id, periode)
        total_debit, total_credit = verifier_equilibre_lignes(lignes)

        ecriture_id = uuid4()
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ecritures_comptables (
                    id, organization_id, journal_code, periode, date_ecriture,
                    libelle, piece_ref, statut, total_debit, total_credit, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'BROUILLARD', %s, %s, %s)
                """,
                (
                    str(ecriture_id),
                    str(organization_id),
                    journal,
                    periode,
                    date_ecriture,
                    libelle.strip(),
                    piece_ref,
                    total_debit,
                    total_credit,
                    str(acteur_id),
                ),
            )
            for ligne in lignes:
                cur.execute(
                    """
                    INSERT INTO lignes_ecriture_comptable (
                        id, ecriture_id, organization_id, compte_pcg, libelle_ligne, debit, credit
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid4()),
                        str(ecriture_id),
                        str(organization_id),
                        ligne.compte_pcg.strip(),
                        ligne.libelle_ligne,
                        ligne.debit.quantize(QUANT_CENT),
                        ligne.credit.quantize(QUANT_CENT),
                    ),
                )

        _enregistrer_audit(
            self.postgres_audit,
            organization_id=organization_id,
            acteur_id=acteur_id,
            action="COMPTA_ECRITURE_CREEE",
            details={
                "ecriture_id": str(ecriture_id),
                "journal_code": journal,
                "periode": periode,
                "total": f"{total_debit:.2f}",
            },
        )

        return EcritureComptable(
            id=ecriture_id,
            organization_id=organization_id,
            journal_code=journal,
            periode=periode,
            date_ecriture=date_ecriture,
            libelle=libelle.strip(),
            piece_ref=piece_ref,
            statut="BROUILLARD",
            total_debit=total_debit,
            total_credit=total_credit,
            lignes=tuple(lignes),
        )

    def valider_ecriture(
        self,
        *,
        organization_id: UUID,
        ecriture_id: UUID,
        acteur_id: UUID,
    ) -> EcritureComptable:
        self._verifier_dossier_modifiable(organization_id)
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT periode, statut
                FROM ecritures_comptables
                WHERE id = %s AND organization_id = %s
                """,
                (str(ecriture_id), str(organization_id)),
            )
            meta = cur.fetchone()
            if meta is None:
                raise LookupError("Écriture comptable introuvable.")
            self._verifier_periode_ouverte(organization_id, str(meta[0]))

            cur.execute(
                """
                UPDATE ecritures_comptables
                SET statut = 'VALIDEE', validated_by = %s, validated_at = NOW()
                WHERE id = %s AND organization_id = %s AND statut = 'BROUILLARD'
                RETURNING journal_code, periode, date_ecriture, libelle, piece_ref,
                          statut, total_debit, total_credit
                """,
                (str(acteur_id), str(ecriture_id), str(organization_id)),
            )
            row = cur.fetchone()
            if row is None:
                raise EcritureBloqueeError(
                    f"Écriture déjà en statut {meta[1]!r} : validation impossible."
                )

            cur.execute(
                """
                SELECT compte_pcg, libelle_ligne, debit, credit
                FROM lignes_ecriture_comptable
                WHERE ecriture_id = %s AND organization_id = %s
                """,
                (str(ecriture_id), str(organization_id)),
            )
            lignes_rows = cur.fetchall()

        _enregistrer_audit(
            self.postgres_audit,
            organization_id=organization_id,
            acteur_id=acteur_id,
            action="COMPTA_ECRITURE_VALIDEE",
            details={"ecriture_id": str(ecriture_id), "periode": row[1]},
        )

        lignes = tuple(
            LigneEcritureInput(
                compte_pcg=r[0],
                libelle_ligne=r[1],
                debit=Decimal(str(r[2])),
                credit=Decimal(str(r[3])),
            )
            for r in lignes_rows
        )
        return EcritureComptable(
            id=ecriture_id,
            organization_id=organization_id,
            journal_code=row[0],
            periode=row[1],
            date_ecriture=row[2],
            libelle=row[3],
            piece_ref=row[4],
            statut=row[5],
            total_debit=Decimal(str(row[6])),
            total_credit=Decimal(str(row[7])),
            lignes=lignes,
        )


def lister_ecritures(
    *,
    conn: Any,
    organization_id: UUID,
    periode: str | None = None,
    journal_code: str | None = None,
    statut: str | None = None,
) -> list[dict[str, Any]]:
    """Retourne les écritures d'une organisation avec leurs lignes, filtrées."""
    clauses = ["e.organization_id = %s"]
    params: list[Any] = [str(organization_id)]

    if periode:
        clauses.append("e.periode = %s")
        params.append(periode.strip())
    if journal_code:
        clauses.append("e.journal_code = %s")
        params.append(journal_code.strip().upper())
    if statut:
        clauses.append("e.statut = %s")
        params.append(statut.strip().upper())

    where_sql = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                e.id, e.organization_id, e.journal_code, e.periode, e.date_ecriture,
                e.libelle, e.piece_ref, e.statut, e.total_debit, e.total_credit
            FROM ecritures_comptables e
            WHERE {where_sql}
            ORDER BY e.date_ecriture DESC, e.created_at DESC
            """,
            tuple(params),
        )
        ecriture_rows = cur.fetchall()
        if not ecriture_rows:
            return []

        ids = [str(r[0]) for r in ecriture_rows]
        placeholders = ", ".join(["%s"] * len(ids))
        cur.execute(
            f"""
            SELECT ecriture_id, compte_pcg, libelle_ligne, debit, credit
            FROM lignes_ecriture_comptable
            WHERE organization_id = %s AND ecriture_id IN ({placeholders})
            ORDER BY id ASC
            """,
            tuple([str(organization_id), *ids]),
        )
        lignes_par_ecriture: dict[str, list[dict[str, Any]]] = {eid: [] for eid in ids}
        for eid, compte_pcg, libelle_ligne, debit_raw, credit_raw in cur.fetchall():
            lignes_par_ecriture.setdefault(str(eid), []).append(
                {
                    "compte_pcg": compte_pcg,
                    "debit": f"{Decimal(str(debit_raw)).quantize(QUANT_CENT):.2f}",
                    "credit": f"{Decimal(str(credit_raw)).quantize(QUANT_CENT):.2f}",
                    "libelle_ligne": libelle_ligne,
                }
            )

    result: list[dict[str, Any]] = []
    for (
        eid,
        org_id,
        j_code,
        per,
        dt,
        lib,
        piece_ref,
        st,
        tot_d,
        tot_c,
    ) in ecriture_rows:
        eid_str = str(eid)
        result.append(
            {
                "id": eid_str,
                "organization_id": str(org_id),
                "journal_code": j_code,
                "periode": per,
                "date_ecriture": dt.isoformat(),
                "libelle": lib,
                "piece_ref": piece_ref,
                "statut": st,
                "total_debit": f"{Decimal(str(tot_d)).quantize(QUANT_CENT):.2f}",
                "total_credit": f"{Decimal(str(tot_c)).quantize(QUANT_CENT):.2f}",
                "lignes": lignes_par_ecriture.get(eid_str, []),
            }
        )
    return result


def calculer_balance_generale(
    *,
    conn: Any,
    organization_id: UUID,
    periode: str | None = None,
    inclure_brouillard: bool = False,
) -> dict[str, Any]:
    """Agrège débit, crédit et soldes par compte PCG."""
    clauses = ["e.organization_id = %s"]
    params: list[Any] = [str(organization_id)]

    if not inclure_brouillard:
        clauses.append("e.statut = 'VALIDEE'")
    if periode:
        clauses.append("e.periode = %s")
        params.append(periode.strip())

    where_sql = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                l.compte_pcg,
                COALESCE(SUM(l.debit), 0) AS total_debit,
                COALESCE(SUM(l.credit), 0) AS total_credit
            FROM ecritures_comptables e
            JOIN lignes_ecriture_comptable l
              ON l.ecriture_id = e.id
             AND l.organization_id = e.organization_id
            WHERE {where_sql}
            GROUP BY l.compte_pcg
            ORDER BY l.compte_pcg ASC
            """,
            tuple(params),
        )
        rows = cur.fetchall()

    comptes: list[dict[str, Any]] = []
    somme_debit = Decimal("0.00")
    somme_credit = Decimal("0.00")
    somme_solde_deb = Decimal("0.00")
    somme_solde_cred = Decimal("0.00")

    for compte_pcg, deb_raw, cred_raw in rows:
        deb = Decimal(str(deb_raw)).quantize(QUANT_CENT)
        cred = Decimal(str(cred_raw)).quantize(QUANT_CENT)
        diff = deb - cred
        solde_deb = diff if diff > 0 else Decimal("0.00")
        solde_cred = (-diff) if diff < 0 else Decimal("0.00")

        somme_debit += deb
        somme_credit += cred
        somme_solde_deb += solde_deb
        somme_solde_cred += solde_cred

        comptes.append(
            {
                "compte_pcg": str(compte_pcg),
                "total_debit": f"{deb:.2f}",
                "total_credit": f"{cred:.2f}",
                "solde_debiteur": f"{solde_deb:.2f}",
                "solde_crediteur": f"{solde_cred:.2f}",
            }
        )

    return {
        "organization_id": str(organization_id),
        "periode": periode,
        "inclure_brouillard": inclure_brouillard,
        "comptes": comptes,
        "total_debit": f"{somme_debit:.2f}",
        "total_credit": f"{somme_credit:.2f}",
        "total_solde_debiteur": f"{somme_solde_deb:.2f}",
        "total_solde_crediteur": f"{somme_solde_cred:.2f}",
        "equilibre": somme_debit == somme_credit,
    }


def formater_balance_csv(balance: dict[str, Any]) -> str:
    """Sérialise une balance générale en CSV UTF-8 (séparateur ';')."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    writer.writerow(
        [
            "ComptePCG",
            "TotalDebit",
            "TotalCredit",
            "SoldeDebiteur",
            "SoldeCrediteur",
        ]
    )
    for cpt in balance["comptes"]:
        writer.writerow(
            [
                cpt["compte_pcg"],
                cpt["total_debit"].replace(".", ","),
                cpt["total_credit"].replace(".", ","),
                cpt["solde_debiteur"].replace(".", ","),
                cpt["solde_crediteur"].replace(".", ","),
            ]
        )
    writer.writerow(
        [
            "TOTAL",
            balance["total_debit"].replace(".", ","),
            balance["total_credit"].replace(".", ","),
            balance["total_solde_debiteur"].replace(".", ","),
            balance["total_solde_crediteur"].replace(".", ","),
        ]
    )
    return "\ufeff" + buf.getvalue()


def calculer_synthese_etats_financiers(
    *,
    conn: Any,
    organization_id: UUID,
    periode: str | None = None,
    inclure_brouillard: bool = False,
) -> dict[str, Any]:
    """Synthèse PCG : compte de résultat (classes 6/7) et bilan (classes 1-5)."""
    balance = calculer_balance_generale(
        conn=conn,
        organization_id=organization_id,
        periode=periode,
        inclure_brouillard=inclure_brouillard,
    )

    charges_total = Decimal("0.00")
    produits_total = Decimal("0.00")
    actif_total = Decimal("0.00")
    passif_total = Decimal("0.00")

    detail_classes: dict[str, dict[str, Decimal]] = {
        str(c): {"debit": Decimal("0.00"), "credit": Decimal("0.00")}
        for c in range(1, 8)
    }

    for cpt in balance["comptes"]:
        num = str(cpt["compte_pcg"]).strip()
        classe = num[:1] if num else "0"
        deb = Decimal(str(cpt["total_debit"])).quantize(QUANT_CENT)
        cred = Decimal(str(cpt["total_credit"])).quantize(QUANT_CENT)

        if classe in detail_classes:
            detail_classes[classe]["debit"] += deb
            detail_classes[classe]["credit"] += cred

        if classe == "6":
            charges_total += deb - cred
        elif classe == "7":
            produits_total += cred - deb
        elif classe in {"2", "3", "4", "5"}:
            actif_total += deb - cred
        elif classe == "1":
            passif_total += cred - deb

    resultat_net = (produits_total - charges_total).quantize(QUANT_CENT)
    passif_avec_resultat = (passif_total + resultat_net).quantize(QUANT_CENT)

    return {
        "organization_id": str(organization_id),
        "periode": periode,
        "inclure_brouillard": inclure_brouillard,
        "compte_de_resultat": {
            "charges": f"{charges_total.quantize(QUANT_CENT):.2f}",
            "produits": f"{produits_total.quantize(QUANT_CENT):.2f}",
            "resultat_net": f"{resultat_net:.2f}",
            "type_resultat": (
                "BENEFICE" if resultat_net > 0 else ("PERTE" if resultat_net < 0 else "NUL")
            ),
        },
        "bilan": {
            "actif": f"{actif_total.quantize(QUANT_CENT):.2f}",
            "passif_hors_resultat": f"{passif_total.quantize(QUANT_CENT):.2f}",
            "passif_avec_resultat": f"{passif_avec_resultat:.2f}",
            "ecart_bilan": f"{(actif_total - passif_avec_resultat).quantize(QUANT_CENT):.2f}",
        },
        "classes_pcg": {
            classe: {
                "debit": f"{vals['debit']:.2f}",
                "credit": f"{vals['credit']:.2f}",
            }
            for classe, vals in detail_classes.items()
        },
    }


def formater_synthese_csv(synthese: dict[str, Any]) -> str:
    """Sérialise la synthèse Compte de Résultat / Bilan en CSV UTF-8 (séparateur ';')."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    writer.writerow(["Section", "Rubrique", "Montant", "Detail"])

    cdr = synthese["compte_de_resultat"]
    writer.writerow(["COMPTE_DE_RESULTAT", "Charges (Classe 6)", cdr["charges"].replace(".", ","), ""])
    writer.writerow(["COMPTE_DE_RESULTAT", "Produits (Classe 7)", cdr["produits"].replace(".", ","), ""])
    writer.writerow(
        [
            "COMPTE_DE_RESULTAT",
            "Resultat Net",
            cdr["resultat_net"].replace(".", ","),
            cdr["type_resultat"],
        ]
    )

    bilan = synthese["bilan"]
    writer.writerow(["BILAN", "Actif (Classes 2-5)", bilan["actif"].replace(".", ","), ""])
    writer.writerow(
        [
            "BILAN",
            "Passif hors resultat (Classe 1)",
            bilan["passif_hors_resultat"].replace(".", ","),
            "",
        ]
    )
    writer.writerow(
        [
            "BILAN",
            "Passif avec resultat",
            bilan["passif_avec_resultat"].replace(".", ","),
            f"Ecart={bilan['ecart_bilan'].replace('.', ',')}",
        ]
    )

    for classe, vals in synthese["classes_pcg"].items():
        writer.writerow(
            [
                "CLASSE_PCG",
                f"Classe {classe}",
                vals["debit"].replace(".", ","),
                f"Credit={vals['credit'].replace('.', ',')}",
            ]
        )

    return "\ufeff" + buf.getvalue()


def calculer_grand_livre(
    *,
    conn: Any,
    organization_id: UUID,
    periode: str | None = None,
    compte_pcg: str | None = None,
    journal_code: str | None = None,
    inclure_brouillard: bool = False,
) -> dict[str, Any]:
    """Retourne le grand livre groupé par compte PCG avec solde cumulé."""
    clauses = ["e.organization_id = %s"]
    params: list[Any] = [str(organization_id)]

    if not inclure_brouillard:
        clauses.append("e.statut = 'VALIDEE'")
    if periode:
        clauses.append("e.periode = %s")
        params.append(periode.strip())
    if compte_pcg:
        clauses.append("l.compte_pcg = %s")
        params.append(compte_pcg.strip())
    if journal_code:
        clauses.append("e.journal_code = %s")
        params.append(journal_code.strip().upper())

    where_sql = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                l.compte_pcg,
                e.id,
                e.date_ecriture,
                e.periode,
                e.journal_code,
                e.piece_ref,
                e.statut,
                COALESCE(l.libelle_ligne, e.libelle) AS libelle,
                l.debit,
                l.credit
            FROM ecritures_comptables e
            JOIN lignes_ecriture_comptable l
              ON l.ecriture_id = e.id
             AND l.organization_id = e.organization_id
            WHERE {where_sql}
            ORDER BY l.compte_pcg ASC, e.date_ecriture ASC, e.created_at ASC, l.id ASC
            """,
            tuple(params),
        )
        rows = cur.fetchall()

    groupes: dict[str, dict[str, Any]] = {}
    soldes_courants: dict[str, Decimal] = {}

    for (
        cpt,
        eid,
        dt,
        per,
        j_code,
        piece_ref,
        st,
        lib,
        deb_raw,
        cred_raw,
    ) in rows:
        cpt_str = str(cpt)
        deb = Decimal(str(deb_raw)).quantize(QUANT_CENT)
        cred = Decimal(str(cred_raw)).quantize(QUANT_CENT)

        if cpt_str not in groupes:
            soldes_courants[cpt_str] = Decimal("0.00")
            groupes[cpt_str] = {
                "compte_pcg": cpt_str,
                "total_debit": Decimal("0.00"),
                "total_credit": Decimal("0.00"),
                "solde_final": Decimal("0.00"),
                "mouvements": [],
            }

        soldes_courants[cpt_str] += deb - cred
        grp = groupes[cpt_str]
        grp["total_debit"] += deb
        grp["total_credit"] += cred
        grp["solde_final"] = soldes_courants[cpt_str]
        grp["mouvements"].append(
            {
                "ecriture_id": str(eid),
                "date_ecriture": dt.isoformat(),
                "periode": per,
                "journal_code": j_code,
                "piece_ref": piece_ref,
                "statut": st,
                "libelle": lib,
                "debit": f"{deb:.2f}",
                "credit": f"{cred:.2f}",
                "solde_cumule": f"{soldes_courants[cpt_str]:.2f}",
            }
        )

    comptes_out = [
        {
            "compte_pcg": g["compte_pcg"],
            "total_debit": f"{g['total_debit']:.2f}",
            "total_credit": f"{g['total_credit']:.2f}",
            "solde_final": f"{g['solde_final']:.2f}",
            "mouvements": g["mouvements"],
        }
        for g in groupes.values()
    ]

    return {
        "organization_id": str(organization_id),
        "periode": periode,
        "compte_pcg": compte_pcg.strip() if compte_pcg else None,
        "journal_code": journal_code.strip().upper() if journal_code else None,
        "inclure_brouillard": inclure_brouillard,
        "comptes": comptes_out,
    }


def formater_grand_livre_csv(grand_livre: dict[str, Any]) -> str:
    """Sérialise un grand livre en CSV UTF-8 (séparateur ';')."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    writer.writerow(
        [
            "ComptePCG",
            "DateEcriture",
            "Periode",
            "Journal",
            "PieceRef",
            "Statut",
            "Libelle",
            "Debit",
            "Credit",
            "SoldeCumule",
        ]
    )
    for cpt in grand_livre["comptes"]:
        for mvt in cpt["mouvements"]:
            writer.writerow(
                [
                    cpt["compte_pcg"],
                    mvt["date_ecriture"],
                    mvt["periode"],
                    mvt["journal_code"],
                    mvt["piece_ref"] or "",
                    mvt["statut"],
                    mvt["libelle"],
                    mvt["debit"].replace(".", ","),
                    mvt["credit"].replace(".", ","),
                    mvt["solde_cumule"].replace(".", ","),
                ]
            )
    return "\ufeff" + buf.getvalue()


def generer_fec_lignes(
    *,
    conn: Any,
    organization_id: UUID,
    periode: str | None = None,
) -> tuple[str, Decimal, Decimal]:
    """Génère le contenu FEC (UTF-8, séparateur '|') pour les écritures VALIDEE."""
    params: list[Any] = [str(organization_id)]
    filtre_periode = ""
    if periode:
        filtre_periode = " AND e.periode = %s"
        params.append(periode.strip())

    query = f"""
        SELECT
            e.id,
            e.journal_code,
            e.date_ecriture,
            e.libelle,
            e.piece_ref,
            e.validated_at,
            l.compte_pcg,
            l.libelle_ligne,
            l.debit,
            l.credit
        FROM ecritures_comptables e
        JOIN lignes_ecriture_comptable l
          ON l.ecriture_id = e.id
         AND l.organization_id = e.organization_id
        WHERE e.organization_id = %s
          AND e.statut = 'VALIDEE'
          {filtre_periode}
        ORDER BY e.date_ecriture ASC, e.created_at ASC, l.id ASC
    """

    with conn.cursor() as cur:
        cur.execute(query, tuple(params))
        rows = cur.fetchall()

    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")
    lines_out: list[str] = ["|".join(FEC_COLONNES)]

    for (
        ecriture_id,
        journal_code,
        date_ecriture,
        libelle,
        piece_ref,
        validated_at,
        compte_pcg,
        libelle_ligne,
        debit_raw,
        credit_raw,
    ) in rows:
        debit = Decimal(str(debit_raw)).quantize(QUANT_CENT)
        credit = Decimal(str(credit_raw)).quantize(QUANT_CENT)
        total_debit += debit
        total_credit += credit

        date_str = date_ecriture.strftime("%Y%m%d")
        valid_str = (
            validated_at.strftime("%Y%m%d") if validated_at is not None else date_str
        )
        journal_lib = JOURNAUX_LIBELLES.get(journal_code, journal_code)
        ecriture_num = str(ecriture_id).replace("-", "")[:12]
        piece_str = (piece_ref or ecriture_num).replace("|", " ").strip()
        ecriture_lib = (libelle_ligne or libelle or "").replace("|", " ").strip()
        compte_str = str(compte_pcg).strip()

        row_vals = (
            journal_code,
            journal_lib,
            ecriture_num,
            date_str,
            compte_str,
            "",
            "",
            "",
            piece_str,
            date_str,
            ecriture_lib,
            _fmt_fec_decimal(debit),
            _fmt_fec_decimal(credit),
            valid_str,
            "",
            "EUR",
        )
        lines_out.append("|".join(row_vals))

    return "\n".join(lines_out) + "\n", total_debit, total_credit
