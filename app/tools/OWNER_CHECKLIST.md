# Qué pedirle al dueño

Solo se usan las herramientas de los proveedores listados en `ENABLED_PROVIDERS`
(por defecto `meta,whatsapp,google_calendar`; X queda apagado y se enciende agregando `x`).
Todo se configura por variables de entorno; ninguna credencial viaja como argumento.

| Qué | Variables | Qué debe entregar el dueño |
|---|---|---|
| Facebook | `META_ACCESS_TOKEN`, `META_PAGE_ID` | Token de página de larga duración con `pages_manage_posts` y `pages_read_engagement`, y el ID de la página. |
| Instagram | `INSTAGRAM_ACCOUNT_ID` (mismo `META_ACCESS_TOKEN`) | Cuenta profesional vinculada a la página, el permiso `instagram_content_publish` y el ID de la cuenta de Instagram. |
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | Número de WhatsApp Business verificado y la app de Meta. |
| Google Calendar | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` | Ver la guía en `app/tools/README.md`. La app de OAuth debe quedar publicada: en modo de prueba el token vence a los 7 días. |

Las herramientas que escriben (`meta_publish_page_post`, `instagram_publish_photo`,
`whatsapp_send_message`, `calendar_create_event`) siempre esperan la aprobación de una persona.
