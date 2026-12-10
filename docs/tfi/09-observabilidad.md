# Etapa 9 · Observabilidad y escalado

## Qué se mide y cómo llega a Prometheus

El stack es el de la clase 6 (`kube-prometheus-stack` 91.9.0, en el namespace `observability`), instalado con `make phishing-obs-up`. Grafana y Prometheus se abren con `make phishing-obs-ui` (puertos 3000 y 9090). La contraseña de Grafana la genera el chart al azar y vive solo en un Secret del cluster.

| Proceso | Métricas | Cómo se recolectan |
|---|---|---|
| API | `phishing_*`: pedidos, dominios por veredicto, latencia, scores, versión del modelo, escrituras a la base | PodMonitor, puerto `http`, `/metrics` |
| Consumer de CT | `stream_*`: recibidos, descartados por motivo, perdidos, cola, llamadas a la API, reconexiones, último mensaje | PodMonitor, puerto `metrics` (9101) |
| Enriquecimiento DNS | `enrich_*`: consultas por registro y resultado, dominios enriquecidos | PodMonitor, puerto `metrics` (9102) |
| Kubernetes | CPU por contenedor, réplicas del HPA | cAdvisor y kube-state-metrics, ya incluidos en el stack |

**PodMonitors y no ServiceMonitors.** El consumer y el enrich no tienen Service, porque nadie los llama. Un PodMonitor los encuentra por la etiqueta del pod y el nombre del puerto, sin crear Services solo para medir.

**Todo viaja con el chart.** Los PodMonitors y las alertas están en `helm/charts/phishing/templates/monitoring.yaml` y se generan solo si el cluster ya tiene los tipos de recurso de Prometheus Operator. Sin el stack, el chart se instala igual que antes (comprobado con `helm template` con y sin `--api-versions`). En `kube-prometheus-stack-values.yaml` se agregó `podMonitorSelectorNilUsesHelmValues: false` y `ruleSelectorNilUsesHelmValues: false`, para que Prometheus tome los PodMonitors y las reglas de cualquier namespace.

## Alertas del caso

Diez reglas en una `PrometheusRule`, validadas con `promtool check rules`. Los umbrales son valores del chart (`monitoring.*`).

| Alerta | Condición | Severidad | Qué indica |
|---|---|---|---|
| `PhishingStreamStalled` | más de 120 s sin mensajes de CT, durante 2 min | warning | el consumer está vivo pero el stream calló |
| `PhishingConsumerDown` | no hay métricas del consumer, durante 5 min | critical | no se revisan dominios nuevos |
| `PhishingConsumerDropping` | `stream_domains_dropped_total` crece | warning | se pierden dominios (`queue_full`, `rejected`, `api_unavailable`) |
| `PhishingApiErrorsFromStream` | más del 5% de llamadas del consumer con 5xx o error de conexión | warning | la API falla vista desde el cliente |
| `PhishingConsumerCpuSaturated` | el consumer usa más de 0,9 núcleos, durante 10 min | warning | el proceso de Python no da abasto (ver hallazgo) |
| `PhishingApiSlow` | p95 de `POST /v1/check` mayor a 1 s, durante 10 min | warning | la API se volvió lenta |
| `PhishingScoringErrors` | el modelo falla con algún dominio | warning | error del modelo o de las features |
| `PhishingDbWritesFailing` | fallan escrituras a PostgreSQL | warning | la API responde, pero se pierden los datos de anticipación |
| `PhishingApiAtMaxReplicas` | el HPA está en el máximo, durante 10 min | warning | falta capacidad, antes de perder dominios |
| `PhishingFlaggedShareHigh` | más del 60% marcado como phishing en 1 h, durante 30 min | info | posible deriva: señal para reentrenar, no una caída |

**Los errores 5xx se miden desde el cliente.** La API cuenta solo 200, 401 y 429 en `phishing_requests_total`. Una caída o un 503 por falta de modelo no pasa por ese contador. El consumer, en cambio, registra cada respuesta en `stream_api_requests_total{status}`. Contar los 5xx también en la API queda como mejora.

**Notificaciones fuera de alcance.** En el stack de clase, Alertmanager está apagado. Las alertas se evalúan y se ven como `pending` o `firing` en Prometheus (`/alerts`) y en Grafana, pero no se envían por mail ni por chat. Para hacerlo bastaría prender Alertmanager con un receptor; las reglas no cambian.

## Dashboard

`observability/dashboards/phishing.json` («Phishing detector (TFI)»), cargado con `make phishing-obs-dashboards` como ConfigMap con la etiqueta `grafana_dashboard=1`. Tiene cuatro bloques: API (modelo en producción, réplicas, veredictos por segundo, porcentaje marcado, latencia, estados, histograma de scores, CPU contra HPA), stream de CT (último mensaje, cola, recibidos y descartados, perdidos, llamadas a la API, reconexiones), PostgreSQL y DNS, y CPU por proceso. Se genera con un script, usa una variable de origen de datos y funciona en cualquier Grafana con Prometheus.

## Escalado

| Proceso | Réplicas | Por qué |
|---|---|---|
| API | HPA por CPU al 60%: de 2 a 8 en GKE, de 1 a 3 en k3d | no guarda estado; el modelo se lee del volumen del registro |
| Consumer | **1, fija** | lee **un** stream: dos réplicas recibirían los mismos certificados y revisarían todo dos veces |
| Enrich | **1, fija** | limitado a 20 consultas DNS por segundo; dos réplicas duplicarían consultas y filas |
| certstream | 1 | es la fuente del stream |

En k3d, con el stream real, el HPA llevó la API de 1 a 3 réplicas al arrancar y la mantuvo ahí (CPU 49% contra un objetivo de 60%). `PhishingApiAtMaxReplicas` pasó a `pending`: con poco margen, la alerta avisa antes de que haya pérdidas.

## Hallazgo: la latencia del cliente era 30 veces la del servidor

Con el stream real en k3d (unos 5.000 dominios por segundo de entrada, 100 a 200 por segundo enviados a la API después de los filtros):

- la API medía un p95 de **unos 300 ms** por lote;
- el consumer medía un p95 de **unos 10 s** (el último bucket del histograma), con `ReadError` en los logs y reconexiones del WebSocket por `keepalive ping timeout`.

La primera sospecha fue que la API estaba limitada por CPU. Los datos la descartaron: las tres réplicas usaban entre 6 y 49 milinúcleos y no tenían *throttling*. El consumer, en cambio, usaba **991 milinúcleos**: un núcleo entero. Es un solo proceso de Python, así que no puede usar más de un núcleo. Con el bucle de eventos saturado, lee tarde las respuestas de la API (de ahí la latencia y los timeouts) y no contesta a tiempo los *ping* del WebSocket (de ahí las reconexiones).

El impacto, por ahora, es acotado: los reintentos funcionan en el primer intento y no hubo `queue_full`, pero cada reconexión pierde alrededor de un segundo de stream. Escalar el consumer no sirve, porque leería el mismo stream. La solución es perfilar dónde gasta la CPU y optimizar el parseo y los filtros, y queda para la etapa 11. Mientras tanto, el problema se ve en el panel «CPU per process» y avisa con `PhishingConsumerCpuSaturated`.

También se midió que certstream usa más de 4 núcleos para emitir el stream completo. En GKE, con nodos `e2-standard-2` (2 vCPU), hay que tenerlo en cuenta para la etapa 11.

## Tropiezos

- **Migración que no arrancaba en k3d.** El release local era de la etapa 6, anterior a la ServiceAccount que se agregó en la etapa 7. En un *upgrade*, Helm corre el hook `pre-upgrade` (la migración) antes de crear los recursos nuevos, y el Job esperaba una ServiceAccount que no existía. Se resolvió desinstalando el release `phishing` (PostgreSQL está en otro release y sus datos no se tocaron) e instalando de nuevo. Afecta solo a releases anteriores a la etapa 7; una instalación nueva corre la migración como `post-install`.
- **Grafana sin memoria.** Con el límite de 256 Mi de la clase, Grafana terminó `OOMKilled` al cargar el dashboard del TFI. Se subió a 512 Mi.
- **Contexto de `kubectl`.** Después de apagar GKE, `kubectl` seguía apuntando al cluster borrado, y `k3d cluster start` no cambia el contexto. Como `phishing-obs-up` instala en el contexto activo, conviene mirar `kubectl config current-context` antes de cada instalación (el target lo imprime).
