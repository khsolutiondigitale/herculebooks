# Annexe — Verrouillage fiscal et dérogation tracée

## Séparation stricte
- **Profil fiscal (`fiscal_profiles`)** : régime, pack pays, version de règle, état de verrouillage.
- **Protocole tarifaire SaaS** : plan commercial/abonnement. Les deux ne se pilotent jamais par le même champ.

## États de verrouillage
- `DETECTE_AUTO` : détection initiale (registre ou suggestion IA), non opposable.
- `VERROUILLE_SNAPSHOT` : figé sur la période avec empreinte du pack et de la règle.
- `VERROUILLE_AVEC_DEROGATION` : forçage encadré (ex. option sur les débits ou cas particulier validé).

## Conditions obligatoires de dérogation
1. Rôle habilité (`EXPERT_COMPTABLE` ou `ADMIN_ORG` selon politique).
2. Motif explicite non vide (`override_reason`).
3. Empreinte de pièce justificative (`supporting_doc_hash`) si disponible.
4. Empreinte du payload (`payload_hash`) et journalisation immuable dans `audit_journal`.
