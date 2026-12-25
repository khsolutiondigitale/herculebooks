CREATE TABLE IF NOT EXISTS factures_abonnement (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    periode VARCHAR(7) NOT NULL, -- format YYYY-MM
    siret VARCHAR(14) NOT NULL,
    statut_tarif_source VARCHAR(32) NOT NULL,
    montant_ht NUMERIC(12, 2) NOT NULL,
    taux_tva NUMERIC(5, 4) NOT NULL,
    montant_tva NUMERIC(12, 2) NOT NULL,
    montant_ttc NUMERIC(12, 2) NOT NULL,
    statut_facture VARCHAR(24) NOT NULL DEFAULT 'EMISE', -- EMISE, PAYEE, ANNULEE
    date_emission TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, periode)
);

CREATE INDEX IF NOT EXISTS idx_factures_abonnement_org
    ON factures_abonnement (organization_id, date_emission DESC);