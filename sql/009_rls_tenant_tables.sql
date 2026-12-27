-- Migration 009 : RLS strict sur les 16 tables multi-tenant (colonne organization_id)

DO $$
DECLARE
    t text;
    tables text[] := ARRAY[
        'boites_mail_config',
        'calculs_fiscaux_snapshots',
        'documents_commerciaux',
        'ecritures_comptables',
        'factures_abonnement',
        'lignes_ecriture_comptable',
        'mails_ingerees_log',
        'mandats_cabinet',
        'mouvements_bancaires',
        'periodes_comptables',
        'pieces_justificatives',
        'profils_entites_fiscaux',
        'profils_tarifaires',
        'tiers_commerciaux',
        'webhooks_paiement'
    ];
BEGIN
    FOREACH t IN ARRAY tables LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', t);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY;', t);
        EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I;', t || '_isolation_policy', t);
        EXECUTE format(
            'CREATE POLICY %I ON public.%I FOR ALL ' ||
            'USING (COALESCE(nullif(current_setting(''app.current_org_id'', true), ''''), '''') <> '''' ' ||
            'AND organization_id::text = current_setting(''app.current_org_id'', true)) ' ||
            'WITH CHECK (COALESCE(nullif(current_setting(''app.current_org_id'', true), ''''), '''') <> '''' ' ||
            'AND organization_id::text = current_setting(''app.current_org_id'', true));',
            t || '_isolation_policy',
            t
        );
    END LOOP;
END $$;

-- journal_audit : isolation stricte sur SELECT et INSERT (pas de policy UPDATE/DELETE)
ALTER TABLE public.journal_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.journal_audit FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS journal_audit_select_policy ON public.journal_audit;
CREATE POLICY journal_audit_select_policy ON public.journal_audit
FOR SELECT
USING (
    COALESCE(nullif(current_setting('app.current_org_id', true), ''), '') <> ''
    AND organization_id::text = current_setting('app.current_org_id', true)
);

DROP POLICY IF EXISTS journal_audit_insert_policy ON public.journal_audit;
CREATE POLICY journal_audit_insert_policy ON public.journal_audit
FOR INSERT
WITH CHECK (
    COALESCE(nullif(current_setting('app.current_org_id', true), ''), '') <> ''
    AND organization_id::text = current_setting('app.current_org_id', true)
);
