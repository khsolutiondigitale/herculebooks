
CREATE TABLE IF NOT EXISTS profils_entites_fiscaux (
    organization_id UUID PRIMARY KEY REFERENCES organisations(id) ON DELETE CASCADE,
    nature_personne VARCHAR(16) NOT NULL CHECK (nature_personne IN ('MORALE', 'PHYSIQUE')),
    forme_juridique VARCHAR(32) NOT NULL,
    statut_dirigeant VARCHAR(32) NOT NULL CHECK (
        statut_dirigeant IN ('ASSIMILE_SALARIE', 'TNS', 'MICRO', 'AUTRE')
    ),
    assujetti_tva BOOLEAN NOT NULL DEFAULT TRUE,
    regime_tva VARCHAR(32) NOT NULL CHECK (
        regime_tva IN ('FRANCHISE_BASE', 'REEL_SIMPLIFIE', 'REEL_NORMAL', 'MINI_REEL', 'EXONERE')
    ),
    periodicite_tva VARCHAR(16) NOT NULL CHECK (
        periodicite_tva IN ('MENSUEL', 'TRIMESTRIEL', 'SEMESTRIEL', 'ANNUEL')
    ),
    regime_imposition VARCHAR(16) NOT NULL CHECK (
        regime_imposition IN ('IS', 'IR_BIC', 'IR_BNC', 'IR_BA', 'MICRO', 'EXONERE')
    ),
    periodicite_impot VARCHAR(16) NOT NULL CHECK (
        periodicite_impot IN ('MENSUEL', 'TRIMESTRIEL', 'SEMESTRIEL', 'ANNUEL')
    ),
    periodicite_social VARCHAR(16) NOT NULL CHECK (
        periodicite_social IN ('MENSUEL', 'TRIMESTRIEL', 'SEMESTRIEL', 'ANNUEL')
    ),
    ca_annuel_ht NUMERIC(14, 2) NOT NULL DEFAULT 0.00 CHECK (ca_annuel_ht >= 0),
    masse_salariale_annuelle NUMERIC(14, 2) NOT NULL DEFAULT 0.00 CHECK (masse_salariale_annuelle >= 0),
    effectif_etp NUMERIC(8, 2) NOT NULL DEFAULT 0.00 CHECK (effectif_etp >= 0),
    nb_alternants INTEGER NOT NULL DEFAULT 0 CHECK (nb_alternants >= 0),
    est_entite_liee_groupe BOOLEAN NOT NULL DEFAULT FALSE,
    dispositifs_actifs JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_mise_a_jour VARCHAR(32) NOT NULL DEFAULT 'MANUEL',
    updated_by UUID NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS baremes_reglementaires (
    id UUID PRIMARY KEY,
    code_regle VARCHAR(64) NOT NULL,
    domaine VARCHAR(24) NOT NULL CHECK (
        domaine IN ('TVA', 'SOCIAL', 'IS', 'IR', 'AIDES', 'ALTERNANCE', 'TAXES')
    ),
    version VARCHAR(32) NOT NULL,
    date_effet DATE NOT NULL,
    date_fin DATE NULL,
    regle_json JSONB NOT NULL,
    source_ref VARCHAR(255) NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bareme_code_version UNIQUE (code_regle, version),
    CONSTRAINT chk_bareme_dates CHECK (date_fin IS NULL OR date_fin >= date_effet)
);

CREATE INDEX IF NOT EXISTS idx_baremes_lookup
    ON baremes_reglementaires (code_regle, date_effet DESC);

CREATE TABLE IF NOT EXISTS calculs_fiscaux_snapshots (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    periode VARCHAR(7) NOT NULL,
    domaine VARCHAR(24) NOT NULL,
    profil_snapshot JSONB NOT NULL,
    baremes_utilises JSONB NOT NULL,
    resultat_json JSONB NOT NULL,
    ecriture_brouillard_id UUID NULL,
    calcule_par VARCHAR(32) NOT NULL DEFAULT 'MOTEUR_DETERMINISTE',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_calculs_org_periode
    ON calculs_fiscaux_snapshots (organization_id, periode, domaine);
