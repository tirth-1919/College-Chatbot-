-- Keep signed RLS context verification compatible with Supabase's extensions schema.
BEGIN;

CREATE OR REPLACE FUNCTION auth_private.is_request_context_valid()
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, auth_private
AS $function$
DECLARE
    v_user_id text;
    v_college_id text;
    v_super_admin text;
    v_email_verified text;
    v_expires_at text;
    v_secret bytea;
    v_payload text;
    v_expected text;
    v_actual text;
    v_crypto_schema text;
    v_signature bytea;
BEGIN
    v_user_id := COALESCE(current_setting('app.current_user_id', true), '');
    v_college_id := COALESCE(current_setting('app.current_college_id', true), '');
    v_super_admin := COALESCE(current_setting('app.is_super_admin', true), '0');
    v_email_verified := COALESCE(current_setting('app.email_verification_authorized', true), '0');
    v_expires_at := COALESCE(current_setting('app.request_context_expires_at', true), '');
    v_actual := COALESCE(current_setting('app.request_context_signature', true), '');

    IF v_expires_at !~ '^[0-9]{1,12}$'
       OR v_super_admin NOT IN ('0', '1')
       OR v_email_verified NOT IN ('0', '1')
       OR v_actual = ''
       THEN
        RETURN false;
    END IF;

    IF v_expires_at::bigint < extract(epoch FROM statement_timestamp())::bigint
       OR v_expires_at::bigint > extract(epoch FROM statement_timestamp())::bigint + 300 THEN
        RETURN false;
    END IF;

    SELECT key.secret
      INTO v_secret
      FROM auth_private.rls_context_keys AS key
     WHERE key.is_active
     ORDER BY key.created_at DESC
     LIMIT 1;
    IF v_secret IS NULL THEN
        RETURN false;
    END IF;

    SELECT nsp.nspname
      INTO v_crypto_schema
      FROM pg_catalog.pg_extension AS ext
      JOIN pg_catalog.pg_namespace AS nsp
        ON nsp.oid = ext.extnamespace
     WHERE ext.extname = 'pgcrypto';
    IF v_crypto_schema IS NULL THEN
        RETURN false;
    END IF;

    v_payload := 'v1|' || v_user_id || '|' || v_college_id || '|'
        || v_super_admin || '|' || v_email_verified || '|' || v_expires_at;
    EXECUTE format(
        'SELECT %I.hmac(convert_to($1, ''UTF8''), $2, ''sha256'')',
        v_crypto_schema
    )
       INTO v_signature
       USING v_payload, v_secret;

    v_expected := rtrim(
        translate(
            replace(encode(v_signature, 'base64'), E'\n', ''),
            '+/',
            '-_'
        ),
        '='
    );
    RETURN v_actual = v_expected;
EXCEPTION WHEN OTHERS THEN
    RETURN false;
END;
$function$;

COMMIT;
