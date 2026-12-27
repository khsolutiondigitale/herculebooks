# Annexe — Matrice pays (FR / BE / ES)

| Critère | France (`FR`) | Belgique (`BE`) | Espagne (`ES` — V2) |
| :--- | :--- | :--- | :--- |
| **Statut lancement** | V1 (lancement) | V1 (lancement) | V2 (`country_pack`) |
| **Identifiants légaux** | SIREN / SIRET, TVA FR | BCE / KBO, TVA BE | NIF / CIF, VAT ES |
| **Formats & réseaux** | Factur-X (CII), UBL, FEC, PA/PDP | Peppol BIS 3.0 (UBL 2.1), e-FFF | EN 16931, formats locaux |
| **TVA & régimes** | Encaissements / débits, CA3 | Périodique BE, autoliquidation | Régimes généraux / spéciaux |
| **Plan local cible** | PCG | PCMN | PGC local (à mapper) |

## Règle d'extensibilité
L'ajout d'un pays en V2 ne modifie pas les tables cœur : il ajoute un enregistrement `country_pack` versionné et ses correspondances de comptes/taxes.
