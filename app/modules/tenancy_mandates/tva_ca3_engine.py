from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.accounting_ledger import (
    EcritureBloqueeError,
    LigneEcritureInput,
    MoteurEcrituresComptables,
)
from app.modules.tenancy_mandates.fiscal_contract import (
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeTVA,
)

QUANT_CENT = Decimal("0.01")


@dataclass(frozen=True)
class DeclarationCA3:
    organization_id: UUID
    periode: str
    regime_tva: RegimeTVA
    periodicite_tva: PeriodiciteDeclarative
    assujetti_tva: bool
    tva_collectee: Decimal
    tva_deductible_immo: Decimal
    tva_deductible_abs: Decimal
    tva_nette_a_payer: Decimal
    credit_tva: Decimal
    base_ht_estimee: Decimal
    nb_ecritures_validees: int
    ecriture_liquidation_id: UUID | None = None
    detail_par_taux: tuple[dict[str, Any], ...] = ()
    soldes_comptes_tva: tuple[tuple[str, Decimal], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "organization_id": str(self.organization_id),
            "periode": self.periode,
            "regime_tva": self.regime_tva.value,
            "periodicite_tva": self.periodicite_tva.value,
            "assujetti_tva": self.assujetti_tva,
            "tva_collectee": f"{self.tva_collectee:.2f}",
            "tva_deductible_immo": f"{self.tva_deductible_immo:.2f}",
            "tva_deductible_abs": f"{self.tva_deductible_abs:.2f}",
            "tva_nette_a_payer": f"{self.tva_nette_a_payer:.2f}",
            "credit_tva": f"{self.credit_tva:.2f}",
            "base_ht_estimee": f"{self.base_ht_estimee:.2f}",
            "nb_ecritures_validees": self.nb_ecritures_validees,
            "detail_par_taux": list(self.detail_par_taux),
            "ecriture_liquidation_id": (
                str(self.ecriture_liquidation_id) if self.ecriture_liquidation_id else None
            ),
        }


class MoteurTVACA3:
    """Calcule la CA3 depuis les écritures VALIDEE et génère l'OD de liquidation."""

    def __init__(
        self,
        *,
        conn: Any,
        moteur_compta: MoteurEcrituresComptables,
    ) -> None:
        self.conn = conn
        self.moteur_compta = moteur_compta

    def calculer_ca3(
        self,
        *,
        profil: ProfilEntiteFiscal,
        periode: str,
    ) -> DeclarationCA3:
        if not profil.assujetti_tva or profil.regime_tva in {
            RegimeTVA.FRANCHISE_BASE,
            RegimeTVA.EXONERE,
        }:
            return DeclarationCA3(
                organization_id=profil.organization_id,
                periode=periode,
                regime_tva=profil.regime_tva,
                periodicite_tva=profil.periodicite_tva,
                assujetti_tva=False,
                tva_collectee=Decimal("0.00"),
                tva_deductible_immo=Decimal("0.00"),
                tva_deductible_abs=Decimal("0.00"),
                tva_nette_a_payer=Decimal("0.00"),
                credit_tva=Decimal("0.00"),
                base_ht_estimee=Decimal("0.00"),
                nb_ecritures_validees=0,
            )

        rows = self.conn.execute(
            """
            SELECT e.id, l.compte_pcg, l.debit, l.credit
            FROM ecritures_comptables e
            JOIN lignes_ecriture_comptable l ON l.ecriture_id = e.id
            WHERE e.organization_id = %s
              AND e.periode = %s
              AND e.statut = 'VALIDEE'
            """,
            (str(profil.organization_id), periode),
        ).fetchall()

        ecritures_ids = set()
        collectee = Decimal("0.00")
        ded_immo = Decimal("0.00")
        ded_abs = Decimal("0.00")
        base_ht = Decimal("0.00")
        soldes: dict[str, Decimal] = {}
        detail: dict[str, dict[str, Decimal]] = {}

        for e_id, compte, debit, credit in rows:
            ecritures_ids.add(e_id)
            cpt = str(compte).strip()
            d = Decimal(str(debit))
            c = Decimal(str(credit))

            if cpt.startswith(("44571", "44562", "44566")):
                soldes[cpt] = soldes.get(cpt, Decimal("0.00")) + (c - d)
            taux = (Decimal(int(cpt[5:])) / Decimal("10")
                    if len(cpt) == 8 and cpt[5:].isdigit() else None)
            cle = f"{taux:.2f}" if taux is not None else "inconnu"
            if cpt.startswith("44571"):
                collectee += c - d
                e = detail.setdefault(cle, {"collectee": Decimal("0.00"),
                                            "deductible_abs": Decimal("0.00")})
                e["collectee"] += c - d
            elif cpt.startswith("44562"):
                ded_immo += d - c
            elif cpt.startswith("44566"):
                ded_abs += d - c
                e = detail.setdefault(cle, {"collectee": Decimal("0.00"),
                                            "deductible_abs": Decimal("0.00")})
                e["deductible_abs"] += d - c
            elif cpt.startswith("70") or cpt.startswith("60"):
                base_ht += abs(c - d)

        collectee = collectee.quantize(QUANT_CENT)
        ded_immo = ded_immo.quantize(QUANT_CENT)
        ded_abs = ded_abs.quantize(QUANT_CENT)
        base_ht = base_ht.quantize(QUANT_CENT)

        detail_par_taux = []
        for cle in sorted(detail, key=lambda k: (k == "inconnu", k)):
            coll = detail[cle]["collectee"].quantize(QUANT_CENT)
            ded = detail[cle]["deductible_abs"].quantize(QUANT_CENT)
            taux_dec = Decimal(cle) if cle != "inconnu" else None
            base = ((coll * Decimal("100") / taux_dec).quantize(QUANT_CENT)
                    if taux_dec else None)
            detail_par_taux.append({
                "taux": cle,
                "base_ht_collectee": f"{base:.2f}" if base is not None else None,
                "tva_collectee": f"{coll:.2f}",
                "tva_deductible_abs": f"{ded:.2f}",
            })

        solde = (collectee - ded_immo - ded_abs).quantize(QUANT_CENT)
        a_payer = solde if solde > 0 else Decimal("0.00")
        credit = (-solde).quantize(QUANT_CENT) if solde < 0 else Decimal("0.00")

        return DeclarationCA3(
            organization_id=profil.organization_id,
            periode=periode,
            regime_tva=profil.regime_tva,
            periodicite_tva=profil.periodicite_tva,
            assujetti_tva=True,
            tva_collectee=collectee,
            tva_deductible_immo=ded_immo,
            tva_deductible_abs=ded_abs,
            tva_nette_a_payer=a_payer,
            credit_tva=credit,
            base_ht_estimee=base_ht,
            nb_ecritures_validees=len(ecritures_ids),
            detail_par_taux=tuple(detail_par_taux),
            soldes_comptes_tva=tuple(sorted(
                (c, s.quantize(QUANT_CENT)) for c, s in soldes.items() if s != 0)),
        )

    def generer_od_liquidation(
        self,
        *,
        profil: ProfilEntiteFiscal,
        periode: str,
        acteur_id: UUID,
        date_ecriture: date,
        bareme_version: str = "2026.1",
    ) -> DeclarationCA3:
        ca3 = self.calculer_ca3(profil=profil, periode=periode)
        if not ca3.assujetti_tva:
            return ca3

        existant = self.conn.execute(
            """
            SELECT ecriture_brouillard_id
            FROM calculs_fiscaux_snapshots
            WHERE organization_id = %s
              AND periode = %s
              AND domaine = 'TVA'
              AND ecriture_brouillard_id IS NOT NULL
            LIMIT 1
            """,
            (str(profil.organization_id), periode),
        ).fetchone()
        if existant:
            raise EcritureBloqueeError(
                f"Une liquidation TVA existe déjà pour {periode} ({existant[0]})."
            )

        lignes: list[LigneEcritureInput] = []
        # Solde = credit - debit. Collectee > 0 : debit pour solder.
        # Deductible < 0 : credit pour solder. Gere les sous-comptes par taux.
        for compte, solde_cpt in ca3.soldes_comptes_tva:
            if solde_cpt > 0:
                lignes.append(LigneEcritureInput(
                    compte_pcg=compte, debit=solde_cpt, credit=Decimal("0.00"),
                    libelle_ligne=f"Soldage TVA {compte} {periode}"))
            elif solde_cpt < 0:
                lignes.append(LigneEcritureInput(
                    compte_pcg=compte, debit=Decimal("0.00"), credit=-solde_cpt,
                    libelle_ligne=f"Soldage TVA {compte} {periode}"))

        if ca3.tva_nette_a_payer > 0:
            lignes.append(
                LigneEcritureInput(
                    compte_pcg="445510",
                    debit=Decimal("0.00"),
                    credit=ca3.tva_nette_a_payer,
                    libelle_ligne=f"TVA à décaisser {periode}",
                )
            )
        elif ca3.credit_tva > 0:
            lignes.append(
                LigneEcritureInput(
                    compte_pcg="445670",
                    debit=ca3.credit_tva,
                    credit=Decimal("0.00"),
                    libelle_ligne=f"Crédit de TVA à reporter {periode}",
                )
            )

        ecriture_id: UUID | None = None
        if lignes:
            ecriture = self.moteur_compta.creer_ecriture(
                organization_id=profil.organization_id,
                acteur_id=acteur_id,
                journal_code="OD",
                periode=periode,
                date_ecriture=date_ecriture,
                libelle=f"Liquidation TVA CA3 {periode}",
                lignes=lignes,
                piece_ref=f"CA3-{periode}",
            )
            ecriture_id = ecriture.id

        resultat = DeclarationCA3(
            organization_id=ca3.organization_id,
            periode=ca3.periode,
            regime_tva=ca3.regime_tva,
            periodicite_tva=ca3.periodicite_tva,
            assujetti_tva=ca3.assujetti_tva,
            tva_collectee=ca3.tva_collectee,
            tva_deductible_immo=ca3.tva_deductible_immo,
            tva_deductible_abs=ca3.tva_deductible_abs,
            tva_nette_a_payer=ca3.tva_nette_a_payer,
            credit_tva=ca3.credit_tva,
            base_ht_estimee=ca3.base_ht_estimee,
            nb_ecritures_validees=ca3.nb_ecritures_validees,
            ecriture_liquidation_id=ecriture_id,
            detail_par_taux=ca3.detail_par_taux,
            soldes_comptes_tva=ca3.soldes_comptes_tva,
        )

        self.conn.execute(
            """
            INSERT INTO calculs_fiscaux_snapshots (
                id, organization_id, periode, domaine,
                profil_snapshot, baremes_utilises, resultat_json,
                ecriture_brouillard_id, calcule_par
            )
            VALUES (%s, %s, %s, 'TVA', %s::jsonb, %s::jsonb, %s::jsonb, %s, 'MOTEUR_TVA_CA3')
            """,
            (
                str(uuid4()),
                str(profil.organization_id),
                periode,
                json.dumps(profil.to_snapshot()),
                json.dumps({"tva_ca3": bareme_version}),
                json.dumps(resultat.to_dict()),
                str(ecriture_id) if ecriture_id else None,
            ),
        )
        return resultat
