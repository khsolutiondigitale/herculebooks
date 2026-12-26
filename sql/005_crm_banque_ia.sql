CREATE TABLE IF NOT EXISTS tiers_commerciaux (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    type_tiers VARCHAR(16) NOT NULL CHECK (type_tiers IN ('CLIENT', 'FOURNISSEUR', 'MIXTE')),
    code_tiers VARCHAR(32) NOT NULL,
    raison_sociale VARCHAR(255) NOT NULL,
    siret VARCHAR(14) NULL,
    email VARCHAR(255) NULL,
    telephone VARCHAR(32) NULL,
    iban VARCHAR(34) NULL,
    compte_pcg_rattache VARCHAR(16) NOT NULL,
    delai_paiement_jours INTEGER NOT NULL DEFAULT 30 CHECK (delai_paiement_jours >= 0),
    actif BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_tiers_org_code UNIQUE (organization_id, code_tiers)
);

CREATE TABLE IF NOT EXISTS documents_commerciaux (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    tiers_id UUID NOT NULL REFERENCES tiers_commerciaux(id) ON DELETE RESTRICT,
    type_document VARCHAR(16) NOT NULL CHECK (
        type_document IN ('DEVIS', 'BON_COMMANDE', 'FACTURE', 'AVOIR')
    ),
    numero_document VARCHAR(64) NOT NULL,
    document_origine_id UUID NULL REFERENCES documents_commerciaux(id) ON DELETE SET NULL,
    date_emission DATE NOT NULL,
    date_echeance DATE NULL,
    periode_comptable VARCHAR(7) NOT NULL,
    statut VARCHAR(24) NOT NULL CHECK (
        statut IN ('BROUILLON', 'EMIS', 'ACCEPTE', 'CONVERTI', 'COMPTABILISE', 'PAYE', 'ANNULE')
    ),
    montant_ht NUMERIC(14, 2) NOT NULL CHECK (montant_ht >= 0),
    montant_tva NUMERIC(14, 2) NOT NULL CHECK (montant_tva >= 0),
    montant_ttc NUMERIC(14, 2) NOT NULL CHECK (montant_ttc >= 0),
    lignes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    piece_justificative_id UUID NULL REFERENCES pieces_justificatives(id) ON DELETE SET NULL,
    ecriture_comptable_id UUID NULL,
    created_by UUID NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_doc_comm_org_num UNIQUE (organization_id, type_document, numero_document)
);

CREATE INDEX IF NOT EXISTS idx_doc_comm_org_periode
    ON documents_commerciaux (organization_id, periode_comptable, type_document);

CREATE TABLE IF NOT EXISTS mouvements_bancaires (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    compte_banque_pcg VARCHAR(16) NOT NULL DEFAULT '512000',
    reference_externe VARCHAR(128) NOT NULL,
    date_operation DATE NOT NULL,
    date_valeur DATE NULL,
    libelle_banque VARCHAR(512) NOT NULL,
    montant NUMERIC(14, 2) NOT NULL,
    sens VARCHAR(8) NOT NULL CHECK (sens IN ('CREDIT', 'DEBIT')),
    statut_rapprochement VARCHAR(24) NOT NULL DEFAULT 'A_RAPPROCHER' CHECK (
        statut_rapprochement IN ('A_RAPPROCHER', 'RAPPROCHE_AUTO_IA', 'RAPPROCHE_MANUEL', 'ECART_A_VERIFIER')
    ),
    score_confiance_ia NUMERIC(4, 3) NOT NULL DEFAULT 0.000,
    document_commercial_id UUID NULL REFERENCES documents_commerciaux(id) ON DELETE SET NULL,
    ecriture_reglement_id UUID NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_mvt_banque_org_ref UNIQUE (organization_id, reference_externe)
);

CREATE INDEX IF NOT EXISTS idx_mvt_banque_org_statut
    ON mouvements_bancaires (organization_id, statut_rapprochement, date_operation DESC);
