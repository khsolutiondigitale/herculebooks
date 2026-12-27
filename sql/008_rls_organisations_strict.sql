-- Migration 008 : Durcissement RLS strict sur public.organisations
ALTER TABLE public.organisations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organisations FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS org_isolation_policy ON public.organisations;

CREATE POLICY org_isolation_policy ON public.organisations
FOR ALL
USING (
    COALESCE(nullif(current_setting('app.current_org_id', true), ''), '') <> ''
    AND id::text = current_setting('app.current_org_id', true)
)
WITH CHECK (
    COALESCE(nullif(current_setting('app.current_org_id', true), ''), '') <> ''
    AND id::text = current_setting('app.current_org_id', true)
);
