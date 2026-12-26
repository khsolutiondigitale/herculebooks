from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.accounting_ledger import (
    LigneEcritureInput,
    MoteurEcrituresComptables,
)
from app.modules.tenancy_mandates.fiscal_contract import (
    BaremeReglementaire,
    DomaineReglementaire,
    PeriodiciteDeclarative,
    ProfilEntiteFiscal,
    RegimeImposition,
    StatutDirigeant,
    selectionner_bareme_actif,
)

QUANT_CENT = Decimal("0.01")

FACTEUR_PERIODE: dict[PeriodiciteDeclarative, Decimal] = {
    PeriodiciteDeclarative.MENSUEL: Decimal("1") / Decimal("12"),
    PeriodiciteDeclarative.TRIMESTRIEL: Decimal("1") / Decimal("4"),
    PeriodiciteDeclarative.SEMESTRIEL: Decimal("1") / Decimal("2"),
    PeriodiciteDeclarative.ANNUEL: Decimal("1"),
}


def _d(val: Any, default: str = "0") -> Decimal:
    if val is None:
        return Decimal(default)
    return Decimal(str(val))


@dataclass(frozen=True)
class BilanFiscalSocial:
    organization_id: UUID
    periode: str
    date_reference: date
    masse_salariale_periode: Decimal
    cotisations_salariales: Decimal
    cotisations_patronales_brutes: Decimal
    aides_et_exonerations_sociales: Decimal
    cotisations_patronales_nettes: Decimal
    prelevement_a_la_source: Decimal
    net_a_payer: Decimal
    regime_imposition: RegimeImposition
    periodicite_impot: PeriodiciteDeclarative
    base_imposable_estimee: Decimal
    reintegrations_fiscales: Decimal
    deductions_et_subventions: Decimal
    impot_periode: Decimal
    cotisations_revenus_dirigeant: Decimal
    total_a_decaisser_periode: Decimal
    echeances_actives: dict[str, str]
    baremes_versions: dict[str, str]
    ecriture_paie_id: UUID | None = None
    ecriture_impot_id: UUID | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "organization_id": str(self.organization_id),
            "periode": self.periode,
            "date_reference": self.date_reference.isoformat(),
            "masse_salariale_periode": f"{self.masse_salariale_periode:.2f}",
            "cotisations_salariales": f"{self.cotisations_salariales:.2f}",
            "cotisations_patronales_brutes": f"{self.cotisations_patronales_brutes:.2f}",
            "aides_et_exonerations_sociales": f"{self.aides_et_exonerations_sociales:.2f}",
            "cotisations_patronales_nettes": f"{self.cotisations_patronales_nettes:.2f}",
            "prelevement_a_la_source": f"{self.prelevement_a_la_source:.2f}",
            "net_a_payer": f"{self.net_a_payer:.2f}",
            "regime_imposition": self.regime_imposition.value,
            "periodicite_impot": self.periodicite_impot.value,
            "base_imposable_estimee": f"{self.base_imposable_estimee:.2f}",
            "reintegrations_fiscales": f"{self.reintegrations_fiscales:.2f}",
            "deductions_et_subventions": f"{self.deductions_et_subventions:.2f}",
            "impot_periode": f"{self.impot_periode:.2f}",
            "cotisations_revenus_dirigeant": f"{self.cotisations_revenus_dirigeant:.2f}",
            "total_a_decaisser_periode": f"{self.total_a_decaisser_periode:.2f}",
            "echeances_actives": dict(self.echeances_actives),
            "baremes_versions": dict(self.baremes_versions),
            "ecriture_paie_id": str(self.ecriture_paie_id) if self.ecriture_paie_id else None,
            "ecriture_impot_id": str(self.ecriture_impot_id) if self.ecriture_impot_id else None,
        }


class MoteurFiscalSocial:
    """Calcule paie/URSSAF, alternance/aides, IS/IR et revenus selon profil + barèmes."""

    def __init__(
        self,
        *,
        conn: Any,
        moteur_compta: MoteurEcrituresComptables,
    ) -> None:
        self.conn = conn
        self.moteur_compta = moteur_compta

    def calculer_bilan(
        self,
        *,
        profil: ProfilEntiteFiscal,
        baremes: list[BaremeReglementaire],
        periode: str,
        date_reference: date,
        resultat_comptable_annuel_estime: Decimal = Decimal("0.00"),
        charges_non_deductibles_annuelles: Decimal = Decimal("0.00"),
        subventions_a_deduire_annuelles: Decimal = Decimal("0.00"),
        dividendes_distribues_periode: Decimal = Decimal("0.00"),
    ) -> BilanFiscalSocial:
        b_social = selectionner_bareme_actif(
            baremes, code_regle="SOCIAL_COTISATIONS", date_reference=date_reference
        )
        b_is = selectionner_bareme_actif(
            baremes, code_regle="IS_BAREME", date_reference=date_reference
        )
        b_ir = selectionner_bareme_actif(
            baremes, code_regle="IR_BAREME", date_reference=date_reference
        )
        b_aides = selectionner_bareme_actif(
            baremes, code_regle="AIDES_ALTERNANCE", date_reference=date_reference
        )

        fact_soc = FACTEUR_PERIODE[profil.periodicite_social]
        masse_sal = (profil.masse_salariale_annuelle * fact_soc).quantize(QUANT_CENT)

        r_soc = b_social.regle_json
        taux_sal = _d(r_soc.get("taux_salarial"), "0.22")
        taux_pat = _d(r_soc.get("taux_patronal"), "0.42")
        taux_pas = _d(r_soc.get("taux_pas_defaut"), "0.05")

        cot_sal = (masse_sal * taux_sal).quantize(QUANT_CENT)
        cot_pat_brut = (masse_sal * taux_pat).quantize(QUANT_CENT)

        r_aides = b_aides.regle_json
        aide_par_alternant_mois = _d(r_aides.get("aide_alternant_mensuelle"), "0")
        taux_exo_alternance = _d(r_aides.get("taux_exo_patronal_alternance"), "0")

        aides_sociales = Decimal("0.00")
        if profil.nb_alternants > 0:
            mois_facteur = Decimal("12") * fact_soc
            aides_sociales += Decimal(profil.nb_alternants) * aide_par_alternant_mois * mois_facteur
            if "EXONERATION_ALTERNANCE" in profil.dispositifs_actifs:
                aides_sociales += (cot_pat_brut * taux_exo_alternance).quantize(QUANT_CENT)

        if "AIDE_EMBAUCHE" in profil.dispositifs_actifs:
            aides_sociales += _d(r_aides.get("aide_embauche_periode"), "0")

        aides_sociales = min(aides_sociales, cot_pat_brut).quantize(QUANT_CENT)
        cot_pat_net = (cot_pat_brut - aides_sociales).quantize(QUANT_CENT)
        pas = (max(masse_sal - cot_sal, Decimal("0.00")) * taux_pas).quantize(QUANT_CENT)
        net_a_payer = max(masse_sal - cot_sal - pas, Decimal("0.00")).quantize(QUANT_CENT)

        fact_imp = FACTEUR_PERIODE[profil.periodicite_impot]
        reintegrations = charges_non_deductibles_annuelles.quantize(QUANT_CENT)
        deductions = subventions_a_deduire_annuelles.quantize(QUANT_CENT)
        base_imp = max(
            resultat_comptable_annuel_estime + reintegrations - deductions,
            Decimal("0.00"),
        ).quantize(QUANT_CENT)

        impot_periode = Decimal("0.00")
        if profil.regime_imposition == RegimeImposition.IS:
            r_is = b_is.regle_json
            seuil_pme = _d(r_is.get("seuil_taux_reduit"), "42500")
            taux_reduit = _d(r_is.get("taux_reduit"), "0.15")
            taux_normal = _d(r_is.get("taux_normal"), "0.25")
            eligible_pme = (
                profil.nature_personne.value == "MORALE"
                and not profil.est_entite_liee_groupe
                and profil.ca_annuel_ht <= _d(r_is.get("plafond_ca_pme"), "10000000")
            )
            if eligible_pme:
                part_reduite = min(base_imp, seuil_pme)
                part_normale = max(base_imp - seuil_pme, Decimal("0.00"))
                impot_annuel = (part_reduite * taux_reduit + part_normale * taux_normal).quantize(
                    QUANT_CENT
                )
            else:
                impot_annuel = (base_imp * taux_normal).quantize(QUANT_CENT)
            impot_periode = (impot_annuel * fact_imp).quantize(QUANT_CENT)
        elif profil.regime_imposition == RegimeImposition.MICRO:
            r_ir = b_ir.regle_json
            abattement = _d(r_ir.get("abattement_micro_bic"), "0.50")
            taux_ir = _d(r_ir.get("taux_ir_forfaitaire"), "0.12")
            base_imp = (profil.ca_annuel_ht * (Decimal("1") - abattement)).quantize(QUANT_CENT)
            impot_periode = (base_imp * taux_ir * fact_imp).quantize(QUANT_CENT)
        elif profil.regime_imposition in {
            RegimeImposition.IR_BIC,
            RegimeImposition.IR_BNC,
            RegimeImposition.IR_BA,
        }:
            r_ir = b_ir.regle_json
            taux_ir_estime = _d(r_ir.get("taux_effectif_estime"), "0.20")
            impot_periode = (base_imp * taux_ir_estime * fact_imp).quantize(QUANT_CENT)

        cot_dirigeant = Decimal("0.00")
        if profil.statut_dirigeant == StatutDirigeant.TNS:
            cot_dirigeant = (base_imp * fact_soc * _d(r_soc.get("taux_tns"), "0.45")).quantize(
                QUANT_CENT
            )
        if dividendes_distribues_periode > 0 and profil.nature_personne.value == "MORALE":
            taux_pfu = _d(r_is.get("taux_prelevement_distributions"), "0.30")
            cot_dirigeant = (
                cot_dirigeant + dividendes_distribues_periode * taux_pfu
            ).quantize(QUANT_CENT)

        total_a_decaisser = (
            cot_sal + cot_pat_net + pas + impot_periode + cot_dirigeant
        ).quantize(QUANT_CENT)

        return BilanFiscalSocial(
            organization_id=profil.organization_id,
            periode=periode,
            date_reference=date_reference,
            masse_salariale_periode=masse_sal,
            cotisations_salariales=cot_sal,
            cotisations_patronales_brutes=cot_pat_brut,
            aides_et_exonerations_sociales=aides_sociales,
            cotisations_patronales_nettes=cot_pat_net,
            prelevement_a_la_source=pas,
            net_a_payer=net_a_payer,
            regime_imposition=profil.regime_imposition,
            periodicite_impot=profil.periodicite_impot,
            base_imposable_estimee=base_imp,
            reintegrations_fiscales=reintegrations,
            deductions_et_subventions=deductions,
            impot_periode=impot_periode,
            cotisations_revenus_dirigeant=cot_dirigeant,
            total_a_decaisser_periode=total_a_decaisser,
            echeances_actives={
                "tva": profil.periodicite_tva.value,
                "social": profil.periodicite_social.value,
                "impot": profil.periodicite_impot.value,
            },
            baremes_versions={
                DomaineReglementaire.SOCIAL.value: b_social.version,
                DomaineReglementaire.IS.value: b_is.version,
                DomaineReglementaire.IR.value: b_ir.version,
                DomaineReglementaire.AIDES.value: b_aides.version,
            },
        )

    def generer_ecritures_et_snapshot(
        self,
        *,
        profil: ProfilEntiteFiscal,
        baremes: list[BaremeReglementaire],
        periode: str,
        date_reference: date,
        acteur_id: UUID,
        resultat_comptable_annuel_estime: Decimal = Decimal("0.00"),
        charges_non_deductibles_annuelles: Decimal = Decimal("0.00"),
        subventions_a_deduire_annuelles: Decimal = Decimal("0.00"),
        dividendes_distribues_periode: Decimal = Decimal("0.00"),
    ) -> BilanFiscalSocial:
        bilan = self.calculer_bilan(
            profil=profil,
            baremes=baremes,
            periode=periode,
            date_reference=date_reference,
            resultat_comptable_annuel_estime=resultat_comptable_annuel_estime,
            charges_non_deductibles_annuelles=charges_non_deductibles_annuelles,
            subventions_a_deduire_annuelles=subventions_a_deduire_annuelles,
            dividendes_distribues_periode=dividendes_distribues_periode,
        )

        ecriture_paie_id: UUID | None = None
        if bilan.masse_salariale_periode > 0:
            total_urssaf = (bilan.cotisations_salariales + bilan.cotisations_patronales_nettes).quantize(
                QUANT_CENT
            )
            lignes_paie = [
                LigneEcritureInput(
                    compte_pcg="641000",
                    debit=bilan.masse_salariale_periode,
                    credit=Decimal("0.00"),
                    libelle_ligne=f"Rémunérations brutes {periode}",
                ),
                LigneEcritureInput(
                    compte_pcg="645000",
                    debit=bilan.cotisations_patronales_nettes,
                    credit=Decimal("0.00"),
                    libelle_ligne=f"Charges patronales nettes {periode}",
                ),
                LigneEcritureInput(
                    compte_pcg="421000",
                    debit=Decimal("0.00"),
                    credit=bilan.net_a_payer,
                    libelle_ligne=f"Personnel rémunérations dues {periode}",
                ),
                LigneEcritureInput(
                    compte_pcg="431000",
                    debit=Decimal("0.00"),
                    credit=total_urssaf,
                    libelle_ligne=f"URSSAF / Organismes sociaux {periode}",
                ),
            ]
            if bilan.prelevement_a_la_source > 0:
                lignes_paie.append(
                    LigneEcritureInput(
                        compte_pcg="442100",
                        debit=Decimal("0.00"),
                        credit=bilan.prelevement_a_la_source,
                        libelle_ligne=f"Prélèvement à la source {periode}",
                    )
                )
            if bilan.aides_et_exonerations_sociales > 0:
                lignes_paie.append(
                    LigneEcritureInput(
                        compte_pcg="649000",
                        debit=Decimal("0.00"),
                        credit=bilan.aides_et_exonerations_sociales,
                        libelle_ligne=f"Aides / exonérations sociales {periode}",
                    )
                )
            somme_d = sum((l.debit for l in lignes_paie), Decimal("0.00"))
            somme_c = sum((l.credit for l in lignes_paie), Decimal("0.00"))
            if somme_d != somme_c:
                ecart = (somme_d - somme_c).quantize(QUANT_CENT)
                if abs(ecart) <= Decimal("0.02"):
                    if ecart > 0:
                        lignes_paie[-1] = LigneEcritureInput(
                            compte_pcg=lignes_paie[-1].compte_pcg,
                            debit=lignes_paie[-1].debit,
                            credit=(lignes_paie[-1].credit + ecart).quantize(QUANT_CENT),
                            libelle_ligne=lignes_paie[-1].libelle_ligne,
                        )
                    else:
                        lignes_paie[0] = LigneEcritureInput(
                            compte_pcg=lignes_paie[0].compte_pcg,
                            debit=(lignes_paie[0].debit - ecart).quantize(QUANT_CENT),
                            credit=lignes_paie[0].credit,
                            libelle_ligne=lignes_paie[0].libelle_ligne,
                        )
            ec_paie = self.moteur_compta.creer_ecriture(
                organization_id=profil.organization_id,
                acteur_id=acteur_id,
                journal_code="OD",
                periode=periode,
                date_ecriture=date_reference,
                libelle=f"Paie & URSSAF {periode}",
                lignes=lignes_paie,
                piece_ref=f"PAIE-{periode}",
            )
            ecriture_paie_id = ec_paie.id

        ecriture_impot_id: UUID | None = None
        total_impot_et_revenus = (bilan.impot_periode + bilan.cotisations_revenus_dirigeant).quantize(
            QUANT_CENT
        )
        if total_impot_et_revenus > 0:
            compte_charge_imp = "695000" if profil.regime_imposition == RegimeImposition.IS else "691000"
            compte_dette_imp = "444000" if profil.regime_imposition == RegimeImposition.IS else "442800"
            ec_imp = self.moteur_compta.creer_ecriture(
                organization_id=profil.organization_id,
                acteur_id=acteur_id,
                journal_code="OD",
                periode=periode,
                date_ecriture=date_reference,
                libelle=f"Impôt / cotisations revenus {periode}",
                lignes=[
                    LigneEcritureInput(
                        compte_pcg=compte_charge_imp,
                        debit=total_impot_et_revenus,
                        credit=Decimal("0.00"),
                        libelle_ligne=f"Charge fiscale {periode}",
                    ),
                    LigneEcritureInput(
                        compte_pcg=compte_dette_imp,
                        debit=Decimal("0.00"),
                        credit=total_impot_et_revenus,
                        libelle_ligne=f"Dette fiscale {periode}",
                    ),
                ],
                piece_ref=f"IMP-{periode}",
            )
            ecriture_impot_id = ec_imp.id

        resultat = BilanFiscalSocial(
            organization_id=bilan.organization_id,
            periode=bilan.periode,
            date_reference=bilan.date_reference,
            masse_salariale_periode=bilan.masse_salariale_periode,
            cotisations_salariales=bilan.cotisations_salariales,
            cotisations_patronales_brutes=bilan.cotisations_patronales_brutes,
            aides_et_exonerations_sociales=bilan.aides_et_exonerations_sociales,
            cotisations_patronales_nettes=bilan.cotisations_patronales_nettes,
            prelevement_a_la_source=bilan.prelevement_a_la_source,
            net_a_payer=bilan.net_a_payer,
            regime_imposition=bilan.regime_imposition,
            periodicite_impot=bilan.periodicite_impot,
            base_imposable_estimee=bilan.base_imposable_estimee,
            reintegrations_fiscales=bilan.reintegrations_fiscales,
            deductions_et_subventions=bilan.deductions_et_subventions,
            impot_periode=bilan.impot_periode,
            cotisations_revenus_dirigeant=bilan.cotisations_revenus_dirigeant,
            total_a_decaisser_periode=bilan.total_a_decaisser_periode,
            echeances_actives=bilan.echeances_actives,
            baremes_versions=bilan.baremes_versions,
            ecriture_paie_id=ecriture_paie_id,
            ecriture_impot_id=ecriture_impot_id,
        )

        self.conn.execute(
            """
            INSERT INTO calculs_fiscaux_snapshots (
                id, organization_id, periode, domaine,
                profil_snapshot, baremes_utilises, resultat_json,
                ecriture_brouillard_id, calcule_par
            )
            VALUES (%s, %s, %s, 'FISCAL_SOCIAL', %s::jsonb, %s::jsonb, %s::jsonb, %s, 'MOTEUR_FISCAL_SOCIAL')
            """,
            (
                str(uuid4()),
                str(profil.organization_id),
                periode,
                json.dumps(profil.to_snapshot()),
                json.dumps(bilan.baremes_versions),
                json.dumps(resultat.to_dict()),
                str(ecriture_paie_id or ecriture_impot_id) if (ecriture_paie_id or ecriture_impot_id) else None,
            ),
        )
        return resultat
