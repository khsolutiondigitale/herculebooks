CREATE TABLE IF NOT EXISTS webhooks_paiement (
    event_id VARCHAR(128) PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    type_evenement VARCHAR(64) NOT NULL,
    statut_cible VARCHAR(32) NOT NULL,
    reference_externe VARCHAR(128),
    date_traitement TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_webhooks_paiement_org
    ON webhooks_paiement (organization_id, date_traitement DESC);