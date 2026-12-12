# Protocolo del widget `<ai-chat-agent>`

Contrato entre el widget (`widget/`) y el backend. Todo lo descrito aquí está implementado.

## Autenticación

El backend acepta `Authorization: Bearer <JWT>`, `?token=<JWT>` (solo WebSocket) o `X-API-Key`.

Los navegadores no pueden enviar cabeceras personalizadas en un WebSocket. Por eso el widget, si recibe `api-key`:

1. Llama `POST {api-url}/auth/token` con la cabecera `X-API-Key` (existe en `app/api/routes/auth.py`) y recibe `{"access_token", "token_type", "expires_in"}`.
2. Abre `wss://.../chat/ws?token=<access_token>`.

El SSE (`POST /chat/stream`) envía `X-API-Key` directamente. Si el canje falla o el WebSocket no logra abrir tras 3 intentos, el widget cae a SSE.

Limitaciones conocidas: el JWT viaja en la URL del WebSocket y puede quedar en logs de proxies (usar tokens de vida corta). Cada reconexión canjea un token nuevo. La CORS del endpoint `/auth/token` debe permitir el origen que embebe el widget.

## Chat

El chat responde con el agente: guard de entrada y salida, memoria, persistencia e idempotencia.

Mensaje del cliente (WebSocket `/chat/ws` o cuerpo de `POST /chat/stream`):

```json
{"prompt":"...","conversation_id":"opcional","request_id":"opcional"}
```

- `prompt`: 1 a 8000 caracteres.
- `conversation_id`: `[A-Za-z0-9_-]`, 1 a 64. Identifica la conversación **dentro del cliente autenticado**: dos clientes con el mismo valor nunca comparten historial. Si falta, el WebSocket usa una conversación por conexión y el SSE una nueva por petición. El widget genera uno aleatorio y lo guarda en `sessionStorage`. Los visitantes que comparten una API key solo se separan por este valor, así que debe ser impredecible.
- `request_id`: `[A-Za-z0-9_.-]`, 1 a 128. Repetirlo con el mismo `prompt` devuelve la misma respuesta sin volver a llamar al modelo; con otro `prompt` da error 409. Si falta, el servidor genera uno.

Respuesta:

- `{"type":"token","text":"..."}` repetido. La respuesta completa se valida con el guard de salida antes de trocearla, así que los fragmentos llegan después de generarla entera.
- `{"type":"approval_required",...}` en lugar de tokens cuando una acción necesita aprobación.
- Termina con `{"type":"done","conversation_id":"...","request_id":"..."}` o con `{"type":"error","message":"...","status":N}`.
- SSE: eventos `token`, `approval_required`, `done` y `error` con el mismo JSON en `data` (el widget usa el nombre del evento como `type`).

| `status` | Motivo |
| --- | --- |
| 409 | Hay una acción pendiente de aprobación, `request_id` reutilizado o turno irrecuperable |
| 422 | El guard de entrada rechazó el mensaje |
| 500 | Error interno |
| 503 | Servicio no configurado o sin persistencia. Sin configuración, `POST /chat/stream` responde HTTP 503 |

Un frame mal formado devuelve `error` sin `status`.

## Reconexión

Backoff exponencial con jitter: `exp = min(15000, 500 * 2^intento)` ms; espera aleatoria en `[exp * 0.5, exp]`. Tras 3 fallos consecutivos sin abrir, se pasa a SSE. Durante los reintentos el widget muestra "Reconectando...".

## Aprobación de acciones (HITL)

### Servidor a cliente

```json
{"type":"approval_required","thread_id":"<uuid>","turn_id":"<uuid>","call_id":"<str>","tool_name":"<str>","parameters":{"...":"..."},"status":"pending_approval"}
```

Se emite por WebSocket, o como `event: approval_required` en el stream SSE, cuando el grafo se detiene esperando aprobación; después llega `done`. Mientras no haya decisión, la conversación no admite mensajes nuevos (409). `thread_id`, `turn_id` y `call_id` identifican la ejecución pendiente. `parameters` es un objeto; el widget lo muestra como texto escapado.

### Cliente a servidor

```json
{"type":"approval","thread_id":"<uuid>","turn_id":"<uuid>","call_id":"<str>","tool_name":"<str>","decision":"approved","reason":"opcional"}
```

**Quién puede aprobar:** solo el cliente autenticado cuyo `users.role` sea `operator` o `admin` (se lee de la base en cada decisión). Con otro rol, o si el cliente no existe en `users`, la decisión se rechaza con `403` (HTTP) o con un frame `error` con `status: 403` (WebSocket, el socket sigue abierto). Por eso el modal solo es útil en un widget cuya API key pertenece a personal autorizado, no en el widget público de los visitantes.

El cliente devuelve tal cual `thread_id`, `turn_id`, `call_id` y `tool_name` del frame `approval_required`. `decision` es `approved` o `rejected`; `reason` es opcional (máx. 1000 caracteres). `decision_id` es opcional: si falta, el servidor deriva uno estable de `thread_id`, `call_id` y `decision`, de modo que repetir el mismo mensaje es inofensivo (idempotente). El aprobador (`approved_by`) es siempre el cliente autenticado; cualquier `approved_by` del cuerpo se ignora.

En WebSocket se envía por el mismo socket. En modo SSE se envía `POST /chat/approval` con el mismo cuerpo JSON y las mismas cabeceras de autenticación (`X-API-Key` o `Authorization`).

### Resultado

```json
{"type":"approval_result","call_id":"<str>","status":"executed","message":"opcional"}
```

`status` es `executed` (aprobada y ejecutada) o `rejected`. `message` es la respuesta final del agente, ya persistida y validada; el widget la muestra como respuesta suya. Una decisión tomada desde el panel de administración no se empuja al chat abierto: la respuesta queda en el historial. Por WebSocket llega como frame; en `POST /chat/approval` la respuesta JSON es `{"call_id","status","message?"}` (el widget le añade `type`). El widget lo muestra como mensaje de sistema en la conversación.

### Aviso al instante de decisiones tomadas en otro lugar **[existe]**

Cuando un operador decide desde el panel (`POST /admin/approvals/{call_id}/decision`) o desde otro chat, cada widget suscrito a esa conversación recibe enseguida, sin escribir nada:

```json
{"type":"approval_result","call_id":"<str>","status":"executed","thread_id":"<uuid>","decided_by":"panel"}
```

`decided_by` es `panel` o `chat`. El widget cierra el modal de esa acción si seguía abierto y lo indica en la conversación ("Un operador decidió desde el panel: ..."). El socket que tomó la decisión recibe solo su respuesta directa, sin `decided_by`, y no un aviso duplicado. Un socket queda suscrito a una conversación al enviar `resume` (abajo); cuando el chat esté conectado al agente, también deberá suscribirse al emitir `approval_required`.

`status` puede ser además `failed`: la acción se aprobó, pero su ejecución falló.

### Retomar una aprobación al recargar **[existe]**

El widget guarda en `sessionStorage` (clave `ai-chat-agent:pending:<api-url>`) la solicitud del modal abierto hasta recibir su `approval_result`. En cada conexión o reconexión del WebSocket envía:

```json
{"type":"resume","thread_id":"<uuid>","call_id":"<str>"}
```

El servidor suscribe el socket a esa conversación y responde con una de estas tres opciones:

| Situación | Respuesta |
| --- | --- |
| La acción sigue pendiente | El mismo `approval_required` de antes; el widget vuelve a abrir el modal |
| Se decidió mientras la página estaba cerrada | `approval_result` con `"resolved_earlier": true` ("Mientras no estabas: ...") |
| No hay nada pendiente | `{"type":"resumed","thread_id":"<uuid>","pending":false}`; el widget borra lo guardado |

Errores: `thread_id` no válido, `422`; conversación inexistente, `404`; servicio no configurado, `503`. El socket sigue abierto. Cualquier cliente autenticado puede retomar: un visitante ve su acción como pendiente, pero aprobarla sigue exigiendo rol `operator` o `admin`. El `thread_id` es un UUID aleatorio que solo conoce el chat que lo recibió; cuando el chat esté conectado al agente, conviene verificar además que la conversación pertenezca al cliente.

En modo SSE no hay aviso al instante ni `resume`: el resultado llega solo como respuesta de `POST /chat/approval`.

Limitación: los avisos viven en la memoria del proceso. Bastan mientras la API corre con un solo proceso (`uvicorn` sin `--workers`). Con varios procesos o instancias hay que publicarlos por Redis pub/sub (`app/chat/notifier.py`).

### Errores

| Situación | HTTP (`POST /chat/approval`) | WebSocket |
| --- | --- | --- |
| Sin credenciales o inválidas | 401 | cierre 1008 al conectar |
| El cliente no tiene rol `operator` ni `admin` en `users` | 403 | `status: 403` |
| Cuerpo mal formado, `decision` inválida, ids no UUID | 422 | `{"type":"error","message":"...","status":422}` |
| Hilo inexistente | 404 | `status: 404` |
| Acción no pendiente, ya decidida de otro modo, o ejecución sin confirmar | 409 | `status: 409` |
| La ejecución de la acción falló (la decisión sí queda registrada) | 502, con `answer` si hay explicación guardada | `status: 502`, con `answer` |
| Servicio de conversación no configurado | 503 | `status: 503` |

`answer` es la explicación del agente, ya persistida y validada: el cuerpo HTTP es `{"detail","answer"}` y el frame WebSocket añade `answer`; el widget la muestra como respuesta del agente. En SSE el widget indica que la decisión se registró y la acción falló.

En la demo local (`ENVIRONMENT=local` explícito, `INTEGRATIONS_SANDBOX=true` y sin credenciales del proveedor) las acciones críticas sociales se simulan: `status` es `executed` y `message` dice que fue una simulación y que no se envió nada.

Repetir la misma decisión devuelve el mismo resultado (200). En WebSocket un frame inválido nunca cierra el socket. Los mensajes de error no incluyen detalles internos.

## CORS

La API solo envía cabeceras CORS a los orígenes listados en `CORS_ALLOWED_ORIGINS` (lista JSON o separada por comas, por ejemplo `https://cliente.example.com,https://otro.example.com`). Vacío (por defecto) no añade ninguna cabecera. No se admite `*` ni credenciales (cookies). Se permiten los métodos `GET`, `POST` y `OPTIONS`, las cabeceras `Authorization`, `Content-Type` y `X-API-Key`, y el preflight se cachea `CORS_MAX_AGE` segundos (600 por defecto). Los WebSocket no pasan por CORS del navegador.

## Quién implementa qué

- Widget: validación del frame, modal accesible (foco atrapado; `Esc` solo mueve el foco a "Rechazar", nunca decide), envío de la decisión con los identificadores y reflejo del resultado.
- Backend (hecho): `POST /chat/approval` y frame `approval` en `WS /chat/ws`, que reanudan el grafo con `ConversationService.decide_tool_call` y responden `approval_result`.
- Backend (hecho): `/chat/ws` y `/chat/stream` ejecutan el agente y emiten `approval_required`.
- Backend (hecho): frame `resume` y avisos al instante (`app/chat/notifier.py`) desde el panel, `POST /chat/approval` y el frame `approval`.
