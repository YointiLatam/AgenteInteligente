BEGIN;

-- Google Calendar guarda en oauth_tokens su token de acceso renovado (cifrado con Fernet), igual
-- que Meta, WhatsApp y X. El refresh token viene de GOOGLE_REFRESH_TOKEN en el entorno.
ALTER TABLE inmobiliaria_pruebas.oauth_tokens
    DROP CONSTRAINT IF EXISTS oauth_tokens_provider_check;
ALTER TABLE inmobiliaria_pruebas.oauth_tokens
    ADD CONSTRAINT oauth_tokens_provider_check
    CHECK (provider IN ('meta', 'whatsapp', 'x', 'google_calendar'));

COMMENT ON TABLE inmobiliaria_pruebas.oauth_tokens IS
    'Tokens OAuth2 cifrados (Fernet) de Meta, WhatsApp, X y Google Calendar; una fila por proveedor.';

COMMIT;
