# Tareas del Trabajo Final

Entre paréntesis, de dónde sale cada requirimiento: **C** = consigna, **P** = devolución de David.
Lo marcado como *adaptar* ya existe en el template de la cátedra y se ajusta al caso.

## Etapa 0 — Repositorio y entorno
- [x] 0.1 Repositorio generado desde el template de la cátedra
- [x] 0.2 Clonado en WSL, `make doctor` y tests del template en verde
- [x] 0.3 README del trabajo final (la guía del template pasa a `docs/`)
- [x] 0.4 Lista de tareas

## Etapa 1 — Datos y sesgo (rama `etapa-1-datos`)
- [x] 1.1 Carpeta `phishing/` con sus dependencias fijadas y `data/` ignorada por git
- [x] 1.2 Normalización de URLs a dominio (`phishing/core/urls.py`)
- [x] 1.3 Tests de la normalización, incluida la misma URL escrita de distintas formas (P)
- [x] 1.4 Descarga del dataset con hash y metadata (C 2.3)
- [x] 1.5 Exploración: estadísticas por clase
- [x] 1.6 Exploración: modelo atajo y prueba de invariancia (P)
- [x] 1.7 Gráfico y reporte `docs/tfi/reportes/01_exploracion.md`
- [x] 1.8 Documento de decisiones `docs/tfi/01-datos-y-sesgo.md`
- [x] 1.9 Dataset a nivel de dominio, con su test
- [x] 1.10 Atajos en el `Makefile` y Pull Request de la etapa

## Etapa 2 — Modelo y servicio de entrenamiento (C 2.2, 2.3)
- [x] Features léxicas del dominio
- [x] Split train/test agrupado por dominio registrable
- [x] v1 Regresión Logística, v2 Random Forest, v3 LightGBM, con validación cruzada
- [x] Métricas en train y test, tiempo de entrenamiento, comparación con la versión anterior
- [x] Versionado `vYYYYMMDD_HHMMSS` con `model.joblib` y `metadata.json`
- [x] Set fijo de casos de control
- [x] Corrección de datos: subdominios legítimos de marcas (Umbrella) y exclusión del phishing alojado en plataformas
- [x] Análisis de umbral, importancia de features y ablación
- [x] Documento de decisiones `docs/tfi/02-modelo.md`

## Etapa 3 — API de servicio (C 2.1, P) — *adaptar* `model/serve.py`
- [x] `POST /v1/check`, `/healthz`, `/metrics`
- [x] Validación de entrada y manejo de errores
- [x] API key por cliente y límite de pedidos
- [x] Listado de versiones (`GET /v1/versions`); la versión activa se cambia con `MODEL_VERSION` y un rollout, nunca `latest` (ver `03-api.md`, sección 7)
- [x] Contrato de la API y política ante fallas `docs/tfi/03-api.md`

## Etapa 4 — Base de datos (C 2.4, P)
- [x] PostgreSQL como StatefulSet (chart de Helm)
- [x] Tablas de predicciones, entrenamientos, versiones y etiquetas tardías
- [x] PostgreSQL local (Docker Compose) y en el CI (contenedor de servicio)
- [x] La API guarda cada verificación sin depender de la base para responder
- [x] Documento de decisiones `docs/tfi/04-base-de-datos.md`

## Etapa 5 — Flujo de la primera capa (P)
- [x] Listener de CertStream (servidor propio), cola y workers; filtros de conocidos y repetidos
- [x] Enriquecimiento DNS solo para sospechosos (la edad del dominio queda fuera: ver `05-flujo.md`, sección 7)
- [x] ~~Dominios recién registrados (lista diaria)~~ fuera de alcance: CT cumple esa función (ver `05-flujo.md`, sección 7)
- [x] Medición del flujo real y del cambio de distribución; documento `docs/tfi/05-flujo.md`

## Etapa 6 — Contenedores y Kubernetes local (C 3) — *adaptar* Dockerfile y `helm/charts/model`
- [x] Imágenes livianas, dependencias fijadas, sin secretos
- [x] Charts de Helm del servicio, los workers y PostgreSQL
- [x] Prueba completa en k3d
- [x] Documento de decisiones `docs/tfi/06-contenedores.md`

## Etapa 7 — Infraestructura en GCP (C 3) — *adaptar* `terraform/`
- [x] GKE, Artifact Registry, bucket de modelos y cuentas de servicio
- [x] Alerta de presupuesto
- [x] Prueba en GKE con Workload Identity y apagado verificado
- [x] Documento de decisiones `docs/tfi/07-gcp.md`

## Etapa 8 — CI/CD (C 3) — *adaptar* `ci.yml` y `deploy.yml`
- [x] Sumar `phishing/` a tests (con PostgreSQL) y build (prueba de humo: `/healthz` 503 sin modelo)
- [x] Identidad sin llaves: federación restringida al repo, publicador y desplegador separados (`ci.tf`)
- [x] Publish con OIDC: `phishing:<sha>` en Artifact Registry (verificado con el merge de la etapa 8: `5603acf`)
- [x] Política de limpieza del repositorio de imágenes (5 más recientes y tags `v*`; el resto, a los 7 días)
- [x] `deploy.yml` manual, solo desde `main`, sin Terraform ni secretos en GitHub
- [x] Primer despliegue desde Actions en GKE (9/12: `phishing:7c943fd`, modelo `v20261130_211552`)
- [x] Documentar en `08-cicd.md`
- [x] Sacar las cargas de otras aulas (`pow/`, `contracts/`)

## Etapa 9 — Observabilidad y escalado (C, P) — *adaptar* `observability/`
- [x] Dashboard del servicio y alertas propias del caso (PodMonitors, 10 alertas en el chart, dashboard «Phishing detector (TFI)»)
- [x] HPA en la API (de 2 a 8 en GKE, de 1 a 3 en k3d); consumer y enrich en 1 réplica a propósito (ver `09-observabilidad.md`)

## Etapa 10 — Reentrenamiento continuo (P)
- [x] Datos nuevos de feeds de phishing y rankings de dominios (OpenPhish, Phishing.Database, Tranco; CronJob cada 6 h)
- [x] Champion/challenger, etiquetas tardías, rollback, protección contra datos falsos (un challenger rechazado, uno promovido: `v20261210_182856`)

## Etapa 11 — Pruebas y análisis (C 4, P) — *adaptar* `loadtest/`
- [ ] Antes de desplegar en GKE: subir `registry/v20261210_182856/` al bucket del registro
- [ ] Perfilar y optimizar el consumer: un núcleo saturado (hallazgo de la etapa 9)
- [ ] API: 1, 3 y 5 réplicas con 1, 2, 5 y 10 peticiones concurrentes
- [ ] Flujo: dominios por segundo, latencia, costo y anticipación respecto de los feeds

## Etapa 12 — Documentación e informe (C 5)
- [ ] Capturas para el informe: dashboard «Phishing detector (TFI)» y `/alerts` en `firing` (antes y después de optimizar el consumer)
- [ ] Diagrama de arquitectura, decisiones, despliegue reproducible, endpoints
- [ ] Resultados con análisis y reflexión crítica
- [ ] Informe en PDF y entrega (hasta el 20/12/2026)
