-- ============================================================================
-- HERCULEbooks - 012_unify_org_and_rls_var.sql
-- Unification canonique : variable RLS app.current_org_id et référentiel
-- organisations (compatibilité tables issues de 004_multi_tenant_core.sql).
-- ============================================================================

DO $$
DECLARE
    t text;
    core_tables text[] := ARRAY[
        'establishments',
        'fiscal_profiles',
        'invoices',
        'invoice_lines',
        'gateway_webhook_events',
        'audit_journal'
    ];
BEGIN
    FOREACH t IN ARRAY core_tables LOOP
        IF to_regclass(format('public.%I', t)) IS NOT NULL THEN
            EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', t);
            EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY;', t);
            EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I;', 'tenant_isolation_' || t, t);
            EXECUTE format(
                'CREATE POLICY %I ON public.%I FOR ALL ' ||
                'USING (COALESCE(nullif(current_setting(''app.current_org_id'', true), ''''), '''') <> '''' ' ||
                'AND organization_id::text = current_setting(''app.current_org_id'', true)) ' ||
                'WITH CHECK (COALESCE(nullif(current_setting(''app.current_org_id'', true), ''''), '''') <> '''' ' ||
                'AND organization_id::text = current_setting(''app.current_org_id'', true));',
                'tenant_isolation_' || t,
                t
            );
        END IF;
    END LOOP;
END $$;

DO $$
BEGIN
    IF to_regclass('public.organizations') IS NULL
       AND to_regclass('public.organisations') IS NOT NULL THEN
        EXECUTE 'CREATE VIEW public.organizations
                 WITH (security_invoker = true)
                 AS SELECT * FROM public.organisations;';
    END IF;
END $$;