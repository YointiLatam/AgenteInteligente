# Herramientas del agente

Cada herramienta hereda de `BaseTool` y define `name`, `description`, `input_model` (Pydantic)
y `execute()`. Todo lo demás lo hace `BaseTool.run()`:

1. valida los argumentos contra `input_model`;
2. si `critical = True` y no hay aprobación, **no ejecuta**: registra `pending_approval`;
3. ejecuta y mide la latencia (`execution_time_ms`);
4. devuelve siempre un `ToolResult` (`executed`, `failed`, `pending_approval`) y **audita** cada
   resultado, también los fallidos.

## Crear una herramienta

```python
class GetStatusInput(BaseModel):
    order_id: str = Field(description="Identificador del pedido")


class GetStatus(BaseTool):
    name = "get_order_status"
    description = "Consulta el estado de un pedido"
    input_model = GetStatusInput

    async def execute(self, args: GetStatusInput) -> dict: ...


TOOLS = [GetStatus]  # en app/tools/catalog/<modulo>.py: se registra sola
```

## Decisiones

- **Errores:** lanzá `ToolError(code, message, retryable)` para fallos esperados. Cualquier otra
  excepción se registra en el log y el agente solo ve `internal_error`, sin detalles.
- **Credenciales:** nunca son argumentos. Las herramientas con API externa declaran `provider` y
  usan `self.http_client()`, que lee el entorno (ver `app/integrations`).
- **Function Calling:** `registry.declarations()` produce la lista para Gemini. Los modelos de
  entrada deben ser planos (sin modelos anidados ni uniones); el registro falla al arrancar si no.
- **Aprobación humana:** `run(..., approved=True, approved_by=...)` es el punto de enganche para
  el flujo HITL; aquí no se implementa.
- **Auditoría:** un fallo al auditar se registra en el log pero no tumba la respuesta.
- **Persistencia:** `PgAuditSink(conexión)` guarda cada ejecución en `tool_audit_log`:
  `build_default_registry(audit=PgAuditSink(connection))`. Sin `audit`, no se registra nada.

## En el agente

`agent_adapter.py` expone este catálogo al grafo: las herramientas con `critical = True` pausan
para aprobación humana y solo se ejecutan con un aprobador en el contexto. `app/conversations/wiring.py`
audita con `ConnectingPgAuditSink` (una conexión corta por registro).

**Simulación local:** con `ENVIRONMENT=local` explícito, `INTEGRATIONS_SANDBOX=true` y ninguna
credencial del proveedor, las herramientas críticas sociales no llaman a la API: devuelven
`{"simulated": true, ...}`, se auditan así y la respuesta final dice que no se envió nada. En
`staging`, `production` o sin `ENVIRONMENT` nunca se simula.

## Tool Hub (tokens OAuth2)

`app/integrations/oauth.py` centraliza el token de acceso de Meta, WhatsApp y X (`TokenHub`):
siembra desde el entorno, renueva antes de expirar (margen de 60 s), serializa la renovación por
proveedor (una sola renovación aunque haya llamadas concurrentes) y, ante un 401, renueva una vez
y reintenta (`HubAuth`). Es opt-in: `build_client(..., hub=get_token_hub())`; sin `hub` se usa el
token estático de siempre. Las herramientas de X (`x_read_recent_posts`, `x_publish_post`, esta
última crítica/HITL) usan el hub solo si están `X_CLIENT_ID`, `X_CLIENT_SECRET` y `X_REFRESH_TOKEN`.

Variables (todas opcionales): `X_BEARER_TOKEN`, `X_CLIENT_ID`, `X_CLIENT_SECRET`,
`X_REFRESH_TOKEN`, `X_ACCESS_TOKEN_EXPIRES_AT` (epoch), `X_USER_ID`, `META_APP_ID`,
`META_APP_SECRET` (habilita `fb_exchange_token` para Meta/WhatsApp; sin ellas el token se usa tal cual).

Persistencia: X rota el refresh token en cada renovación. Con `TOKEN_ENCRYPTION_KEY` y `DATABASE_URL`
el hub guarda los tokens cifrados (Fernet) en `oauth_tokens` (`PgTokenStore`, migración
`migrations/20261113_oauth_tokens.sql`) y sobreviven a reinicios y despliegues. Un bloqueo
advisory de PostgreSQL serializa la renovación entre procesos para que dos instancias no gasten el
mismo refresh token. Sin esas variables se usa `InMemoryTokenStore` (se pierde al reiniciar y el hub lo
avisa en el log). La clave se genera con
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; si
cambia, hay que volver a sembrar los tokens.

## Google Calendar

`app/tools/catalog/google_calendar.py` usa el calendario de la cuenta de la empresa
(yointilatam@gmail.com) con dos herramientas:

| Herramienta | Qué hace | Aprobación |
| --- | --- | --- |
| `calendar_list_events` | Eventos de un rango de hasta 31 días (por defecto, los próximos 7). Con `GOOGLE_CALENDAR_SHOW_DETAILS=false` solo devuelve horarios ocupados, sin títulos ni invitados | No |
| `calendar_create_event` | Crea un evento de hasta 8 horas y envía la invitación a los correos indicados (máximo 10) | Sí (crítica) |

Las fechas sin zona horaria se interpretan en `GOOGLE_CALENDAR_TIMEZONE` (America/Lima). El id del
evento se calcula a partir de su contenido: si una solicitud se repite, Google responde 409 y la
herramienta devuelve el evento que ya existía (`already_existed: true`) en vez de duplicarlo.

El token de acceso de Google dura una hora; el Tool Hub lo renueva solo a partir de
`GOOGLE_REFRESH_TOKEN` y lo guarda cifrado en `oauth_tokens` (migración
`migrations/20261211_oauth_google_calendar.sql`).

### Obtener las credenciales (una sola vez, con la cuenta yointilatam@gmail.com)

1. En [Google Cloud Console](https://console.cloud.google.com/) crea un proyecto y activa la
   **Google Calendar API**.
2. Configura la pantalla de consentimiento OAuth como **Externa**, agrega el alcance
   `https://www.googleapis.com/auth/calendar.events` y **publícala (En producción)**. Si se queda
   en modo de prueba, Google vence el refresh token a los 7 días.
3. En Credenciales crea un **ID de cliente OAuth** de tipo *Aplicación web* con el URI de
   redirección `https://developers.google.com/oauthplayground`.
4. En [OAuth 2.0 Playground](https://developers.google.com/oauthplayground): en el engranaje marca
   *Use your own OAuth credentials* y pega el ID y el secreto del cliente; en el paso 1 escribe el
   alcance de arriba, autoriza con yointilatam@gmail.com y en el paso 2 pulsa
   *Exchange authorization code for tokens*.
5. Copia el **refresh token** a `GOOGLE_REFRESH_TOKEN` (y el ID y el secreto a `GOOGLE_CLIENT_ID` y
   `GOOGLE_CLIENT_SECRET`) en `.env` o en los secretos de GitHub. Nunca lo compartas por chat.

Para comprobar la conexión: `poetry run python scripts/google_calendar_check.py` lista los
próximos 7 días; con `--crear` crea además un evento de prueba de 15 minutos para mañana.
