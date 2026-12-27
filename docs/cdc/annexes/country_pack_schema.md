# Annexe — Contrat `country_pack` et mapping taxes EN 16931

## Objet
Définir le format de configuration versionné par pays pour **HERCULEbooks**, afin d'isoler les règles légales, fiscales et comptables du cœur applicatif.

## Champs obligatoires du pack
- `country_code` : code ISO alpha-2 (`FR`, `BE`, puis `ES`, `DE`, `NL`).
- `pack_version` : version sémantique du pack (ex. `2026.1.0`).
- `effective_date` : date d'entrée en vigueur (`YYYY-MM-DD`).
- `currency_code` : devise légale par défaut (`EUR`).
- `supported_identifiers` : identifiants légaux reconnus (SIREN/SIRET, BCE/KBO, TVA intracommunautaire).
- `supported_formats` : formats d'échange/archive supportés (Factur-X CII, Peppol BIS 3.0 UBL 2.1, FEC).
- `locales` : séparation des 3 couches de langue (interface, IA/assistance, documents légaux) avec conservation du libellé brut source.
- `coa_mapping` : correspondance entre le plan comptable pivot et le plan local (PCG, PCMN).
- `tax_mappings` : correspondance entre codes TVA locaux, catégories EN 16931 (`S`, `AE`, `Z`, `E`, `K`, `G`, `O`), mentions d'exonération/autoliquidation et cases de déclaration.
- `reporting_rules` : obligations e-invoicing / e-reporting et condition de rapprochement bancaire pour la TVA sur encaissements.

## Règle d'intégrité
Chaque pack est stocké avec son empreinte d'intégrité (`payload_hash`) et ne peut pas être écrasé à chaud sur une période déjà clôturée.
