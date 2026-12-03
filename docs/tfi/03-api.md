# Etapa 3 — Contrato de la API

El servicio lo consumen otros sistemas (filtros de correo, extensiones, el consumidor del flujo de dominios nuevos), así que su interfaz es un **contrato**: lo que acá se describe no cambia sin cambiar la versión de la ruta (`/v1`). El código está en `phishing/service/` (`api.py`, `predictor.py`, `access.py`). La especificación OpenAPI completa la genera el propio servicio en `/openapi.json`, y se puede probar en `/docs`.

## 1. Endpoints

| Método y ruta | Auth | Para qué |
|---|---|---|
| `POST /v1/check` | API key | verificar un lote de dominios |
| `GET /v1/versions` | API key | versión del modelo activa (con sus métricas de test) y versiones disponibles |
| `GET /healthz` | no | readiness: 200 con el modelo cargado, 503 si no |
| `GET /metrics` | no | métricas Prometheus |
| `GET /docs` | no | documentación interactiva |

`/healthz` y `/metrics` no piden key porque los consultan Kubernetes y Prometheus dentro del cluster. Desde afuera solo se expone `/v1` (Ingress, etapa 7).

## 2. `POST /v1/check`

Request:

```json
{
  "domains": ["mail.google.com", "galicia-seguridad-login.xyz",
              "https://mercadolibre.com.ar/ofertas", "no es un dominio"],
  "threshold": 0.5
}
```

- `domains`: de 1 a 1000 elementos (`MAX_BATCH`). Puede ser un dominio o una URL completa: el servicio normaliza (saca esquema, `www`, puerto, ruta y usuario, como en `http://paypal.com@evil-site.xyz` → `evil-site.xyz`). Máximo 2048 caracteres por elemento.
- `threshold`: opcional, entre 0 y 1. Si no viene, se usa el umbral por defecto del servidor (0,5).
- `source`: opcional, `"api"` (por defecto) o `"stream"`. Lo usa el consumidor del flujo de Certificate Transparency (etapa 5). Con `"api"` se guarda cada verificación; con `"stream"`, solo los dominios marcados y una muestra al azar del 1% del resto (ver `05-flujo.md`).

Response (200), respuesta real del modelo `v20261130_211552`:

```json
{
  "model_version": "v20261130_211552",
  "threshold": 0.5,
  "summary": {"checked": 4, "phishing": 1, "legitimate": 2, "errors": 1},
  "results": [
    {"input": "mail.google.com", "hostname": "mail.google.com",
     "registrable_domain": "google.com", "score": 0.0021, "is_phishing": false},
    {"input": "galicia-seguridad-login.xyz", "hostname": "galicia-seguridad-login.xyz",
     "registrable_domain": "galicia-seguridad-login.xyz", "score": 0.9993, "is_phishing": true},
    {"input": "https://mercadolibre.com.ar/ofertas", "hostname": "mercadolibre.com.ar",
     "registrable_domain": "mercadolibre.com.ar", "score": 0.1507, "is_phishing": false},
    {"input": "no es un dominio",
     "error": "invalid domain: not a valid hostname: 'no es un dominio'"}
  ]
}
```

Garantías:

- **Un resultado por dominio, en el mismo orden** en que llegaron. El cliente los puede emparejar por posición.
- **Un dominio inválido no hace fallar el lote:** vuelve con `error` y sin `score`, y el resto se procesa.
- **`score` es la probabilidad de phishing** según el modelo (0 a 1). `is_phishing` es solo `score >= threshold`. Cada cliente puede usar el score con su propio umbral según cuánto le cuesta una falsa alarma (ver `02-modelo.md`, sección 5).
- **`model_version` identifica qué modelo respondió**, para poder auditar una decisión después.

## 3. Errores

| Código | Cuándo | Qué hace el cliente |
|---|---|---|
| 401 | falta `X-API-Key` o es inválida | revisar la configuración; no reintentar |
| 413 | más de `MAX_BATCH` dominios | partir el lote |
| 422 | lista vacía, `threshold` fuera de 0–1, campo mal escrito o un elemento de más de 2048 caracteres | corregir el pedido; no reintentar |
| 429 | se superó el límite de dominios por minuto | esperar los segundos del header `Retry-After` y reintentar |
| 503 | el modelo no está cargado | reintentar más tarde, con backoff, y aplicar la política de falla (sección 6) |

Los errores devuelven `{"detail": "..."}` con el motivo.

## 4. Autenticación

- Cada sistema cliente tiene **su propia key**, enviada en el header `X-API-Key`. Así su uso se ve por separado en las métricas (`phishing_requests_total{client=...}`) y se puede revocar una key sin afectar a los demás.
- Las keys se configuran con la variable `API_KEYS="cliente=key,cliente=key"`. En el cluster vienen de un **Secret de Kubernetes**, nunca de git.
- **Sin keys configuradas, el servicio rechaza todo (fail closed).** Un Secret faltante no puede dejar el servicio abierto.
- La comparación de keys se hace en tiempo constante (`hmac.compare_digest`), para que no se pueda adivinar una key midiendo tiempos de respuesta.

## 5. Límite de pedidos

- Es un token bucket por cliente, **contado en dominios**, no en pedidos: 60.000 dominios por minuto por defecto (`RATE_LIMIT_PER_MINUTE`). Un lote de 1000 dominios consume 1000.
- La cuota se recarga de forma continua. Al superarla, el servicio responde 429 con `Retry-After`.
- El servicio no arranca si el límite no alcanza para un lote completo.
- **Limitación:** el contador vive en la memoria de cada réplica, así que con N réplicas un cliente puede llegar a N veces el límite. Protege a cada réplica de ser saturada por un cliente. El límite global por cliente se configura en el Ingress (etapa 7).

## 6. Política ante fallas: fail-open o fail-closed

Hay que separar dos cosas: qué hace el servicio cuando algo anda mal, y qué hace un cliente cuando el servicio no le responde.

**El servicio falla cerrado.** Nunca devuelve un score inventado:

- sin modelo cargado responde 503, y `/healthz` también da 503, así que Kubernetes no le manda tráfico a esa réplica;
- una versión entrenada con otras features o inexistente hace que el servicio no inicie;
- sin API keys rechaza todo;
- una entrada inválida vuelve con `error`, no con un score.

**Cada cliente decide qué hace ante un timeout o un 5xx.** La recomendación depende del costo de cada error:

| Cliente | Política recomendada | Por qué |
|---|---|---|
| Filtro de correo, en línea (extrae los links de cada mail y verifica sus dominios antes de entregarlo) | **fail-open**: si el servicio no responde, entregar el mail igual, registrar que sus links no se verificaron y verificarlos cuando el servicio vuelva (por ejemplo, para marcar o mover el mail después) | Retener todo el correo durante una caída cuesta más que dejar pasar mails sin verificar durante unos minutos. Además, esta es una primera capa: hay otras defensas detrás (el análisis de contenido del propio filtro, el usuario). |
| Extensión de navegador | **fail-open con aviso**: dejar navegar e indicar que el dominio no pudo verificarse | Lo mismo: cortar la navegación ante cada caída haría que el usuario desactive la extensión. |
| Consumidor del flujo de dominios nuevos (etapa 5) | **reintentar con memoria acotada** | No hay un usuario esperando: ante 429 o 503 reintenta con espera creciente. La cola y la deduplicación tienen tamaño fijo, así que en una caída larga se pierden dominios. No se ocultan: se cuentan en `stream_domains_dropped_total` (ver `05-flujo.md`). |
| Un proceso de alto riesgo (por ejemplo, aprobar un pago hacia un dominio) | **fail-closed**: no aprobar sin verificación | Ahí el costo de dejar pasar un phishing es mayor que el de una demora. |

Para cualquier cliente: usar un **timeout corto**, reintentar solo ante 429 (respetando `Retry-After`) y 503 (con backoff), y **no reintentar 4xx**. El valor del timeout se fija con los resultados de las pruebas de carga (etapa 11).

## 7. Versión del modelo

- El servicio carga **una versión explícita** (`MODEL_VERSION`, por ejemplo `v20261130_211552`) y se niega a arrancar sin ella. No existe `latest`, por el mismo motivo por el que no se despliegan imágenes con el tag `:latest`: dos réplicas levantadas en distintos momentos podrían servir modelos distintos, y no se podría recrear el ambiente ni saber qué modelo tomó una decisión.
- La versión queda escrita en la configuración del despliegue (Helm, en git). **Cambiar la versión activa es un commit** que cambia `MODEL_VERSION` y dispara un rollout: todas las réplicas pasan a la versión nueva, y volver atrás es revertir el commit. La promoción automática de la etapa 10 sigue este mismo camino.
- No hay un endpoint para cambiar la versión en caliente: cambiaría solo la réplica que recibió el pedido, y cada réplica podría quedar con un modelo distinto.
- `GET /v1/versions` muestra la versión activa y las disponibles, y cada respuesta de `/v1/check` incluye `model_version`.

## 8. Métricas expuestas

| Métrica | Para qué |
|---|---|
| `phishing_requests_total{client, status}` | uso por cliente; tasa de 401 y 429 |
| `phishing_checks_total{result}` | dominios procesados por resultado (phishing, legitimate, error) |
| `phishing_check_request_seconds` | latencia por pedido |
| `phishing_check_batch_size` | tamaño de los lotes |
| `phishing_score` | distribución de scores: un cambio brusco indica deriva |
| `phishing_model_info{version}` | qué versión sirve cada réplica |

Los dashboards y las alertas se arman en la etapa 9.

## 9. Configuración

| Variable | Default | Descripción |
|---|---|---|
| `MODEL_VERSION` | (obligatoria) | versión explícita del registro |
| `REGISTRY_DIR` | `registry/` del repo | carpeta con las versiones |
| `DEFAULT_THRESHOLD` | 0.5 | umbral cuando el pedido no manda uno |
| `MAX_BATCH` | 1000 | dominios por pedido |
| `API_KEYS` | (vacía: rechaza todo) | `cliente=key,cliente=key` |
| `RATE_LIMIT_PER_MINUTE` | 60000 | dominios por minuto por cliente y réplica |
| `PORT` | 8080 | puerto HTTP |
