# Annexe — Contrat webhooks e-invoicing (Marque Grise)

## Sécurité et transport
- Authentification par signature HMAC et horodatage.
- Clé d'idempotence obligatoire par événement (`organization_id` + `event_id`).

## Événements normalisés
- `invoice.submitted`, `invoice.rejected`, `invoice.accepted`, `invoice.received`, `payment.reported`, `directory.synced`.

## Règles de traitement
- **Doublons** : tout `event_id` déjà reçu pour l'organisation est ignoré sans rejouer d'écriture comptable.
- **Jamais de visa auto** : un retour passerelle ne fait jamais passer directement une pièce en `VALIDE_EXPERT` ; un rejet renvoie vers `A_REVISER` avec le motif Schematron/EN 16931.
- **TVA sur encaissements** : `payment.reported` ne déclenche pas à lui seul la clôture fiscale tant que le rapprochement bancaire n'est pas confirmé.
