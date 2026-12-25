CREATE TABLE IF NOT EXISTS profils_tarifaires (
    organization_id UUID PRIMARY KEY REFERENCES organisations(id) ON DELETE CASCADE,
    siret VARCHAR(14) NOT NULL,
    siren VARCHAR(9) NOT NULL,
    ca_annuel_ht NUMERIC(14, 2),
    nb_salaries INTEGER,
    regime_tva VARCHAR(16),
    forme_juridique VARCHAR(32),
    est_entite_liee_groupe BOOLEAN NOT NULL DEFAULT FALSE,
    source_donnees VARCHAR(64) NOT NULL DEFAULT 'SIRET_SEUL',
    palier_libelle VARCHAR(128) NOT NULL,
    statut_tarif VARCHAR(32) NOT NULL,
    tarif_mensuel_ht NUMERIC(12, 2) NOT NULL,
    tarif_annuel_ht NUMERIC(12, 2) NOT NULL,
    tva_applicable BOOLEAN NOT NULL DEFAULT TRUE,
    champs_manquants JSONB NOT NULL DEFAULT '[]'::jsonb,
    alertes_coherence JSONB NOT NULL DEFAULT '[]'::jsonb,
    date_creation TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    date_mise_a_jour TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    date_expiration_grace TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_profils_tarifaires_statut_grace
    ON profils_tarifaires (statut_tarif, date_expiration_grace);