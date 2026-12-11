# Detector de dominios de phishing — primera capa

Trabajo Final Integrador · Infraestructura Tecnológica para Inteligencia Artificial.
Hernán Esteban Loisa · 2026.

## Qué es

Un servicio que clasifica dominios como sospechosos de phishing **sin abrir la página**: mira solo el nombre (el hostname). Es una primera capa, rápida y barata, que decide qué vale la pena revisar con más detalle.

- **Por API**: otros sistemas (filtros de correo, bots, extensiones del navegador) consultan `POST /v1/check` con uno o muchos dominios.
- **En flujo continuo**: lee los certificados que se emiten en el mundo (Certificate Transparency, ~5.000 nombres por segundo), descarta repetidos y conocidos, y revisa el resto.
- **Se reentrena con datos nuevos**: etiquetas tardías de feeds públicos de phishing, competencia entre el modelo actual y uno nuevo, y promoción solo si el nuevo gana con reglas explícitas.

## Resultados principales

| Qué | Resultado |
|---|---|
| Modelo (LightGBM, test agrupado por dominio registrable) | precisión 0,891 · recall 0,654 · ROC-AUC 0,884 |
| Anticipación frente a OpenPhish | 9 de 9 dominios marcados antes que el feed; mediana de 15,5 horas |
| Champion/challenger | un challenger rechazado (perdía la mitad del phishing nuevo) y uno promovido (`v20261210_182856`) |
| Consumer del stream, después de perfilar y optimizar | CPU de 0,99 a 0,59 núcleos; p95 de los lotes de ~10 s a 0,53 s |
| API en GKE (3 réplicas, lotes de 500) | 8.433 dominios por segundo, sin errores |
| Costo en GKE | ~USD 0,07 por hora por nodo, solo mientras el cluster está prendido (el resto corre en local sin costo) |

El detalle de cada número está en los documentos de `docs/tfi/` (abajo).

## Arquitectura

```mermaid
flowchart LR
    subgraph ext["Fuentes externas"]
        CT[("Certificate Transparency")]
        FEEDS[["OpenPhish · Phishing.Database · Tranco"]]
    end
    CLI(["Clientes: correo, bots, extensiones"])

    subgraph k8s["Cluster Kubernetes · k3d o GKE"]
        CS["certstream"]
        CON["consumer<br/>filtros · dedup · caché"]
        API["API FastAPI<br/>POST /v1/check · HPA"]
        PG[("PostgreSQL<br/>predicciones · versiones · etiquetas")]
        ENR["enrich DNS"]
        FJ["feeds<br/>CronJob cada 6 h"]
        OBS["Prometheus + Grafana<br/>11 alertas"]
    end

    subgraph ml["Ciclo del modelo"]
        DS["ct_dataset"]
        CH["challenge<br/>champion / challenger"]
        REG[("registro de versiones<br/>bucket GCS")]
    end

    subgraph cicd["CI/CD · GitHub Actions con OIDC"]
        CI["ci: test · build · publish"]
        AR[("Artifact Registry")]
        DEP["deploy manual"]
    end

    CT --> CS --> CON -- "lotes de 500" --> API
    CLI --> API
    API --> PG
    ENR --> PG
    FEEDS --> FJ --> PG
    PG --> DS --> CH --> REG
    REG -- "modelo" --> API
    CI --> AR --> DEP --> API
    OBS -. "métricas" .-> API
```

Todo corre con la misma imagen y el mismo chart de Helm, en k3d (local) o en GKE.

## Cómo correrlo

Requisitos: Docker, k3d, kubectl, Helm, [uv](https://docs.astral.sh/uv/) y, para la nube, gcloud y Terraform. `make help` lista todos los atajos.

**El registro de modelos (`registry/`) no se versiona.** Se genera entrenando (etapa 2, necesita el dataset en `data/`) o se baja del bucket:

    gcloud storage rsync -r gs://<proyecto>-phishing-registry/registry registry

Lo mismo vale para la **lista de dominios conocidos** que usa el consumer para filtrar (`data/processed/known_domains.txt`): se genera con `make phishing-umbrella phishing-known-domains` o se baja del bucket:

    gcloud storage cp gs://<proyecto>-phishing-registry/known/known_domains.txt data/processed/

**En local (k3d), sin costo:**

    make test-phishing                                    # la suite de tests
    make phishing-k3d-up                                  # cluster local con el registro montado
    make phishing-k3d-secrets                             # contraseñas al azar, solo en el cluster
    make phishing-k3d-deploy MODEL_VERSION=v20261210_182856
    make phishing-obs-up                                  # Prometheus, Grafana y el dashboard
    make phishing-obs-ui                                  # Grafana :3000 y Prometheus :9090

**En GKE (cobra mientras el cluster está prendido):**

    make phishing-gke-on                                  # Terraform crea el cluster
    make phishing-gke-secrets
    # Actions → deploy → Run workflow (image_tag = SHA publicado por ci, model_version = v...)
    make phishing-gke-off                                 # apaga y borra el disco: deja de cobrar

La configuración real de Terraform (`phishing.tfvars`, `backend.hcl`) no está en el repo; hay ejemplos en `terraform/envs/phishing/`.

## Organización

| Carpeta | Qué contiene |
|---|---|
| `phishing/core/` | normalización de dominios, features, dataset y split agrupado |
| `phishing/training/` | entrenamiento, registro de versiones, dataset con población de CT y champion/challenger |
| `phishing/service/` | la API (FastAPI): autenticación, límite de tasa, métricas |
| `phishing/db/` | esquema de PostgreSQL, migración y acceso |
| `phishing/stream/` | consumer de Certificate Transparency y enriquecimiento DNS |
| `phishing/labels/` | ingesta de feeds de phishing con protección contra datos falsos |
| `phishing/analysis/` | análisis de datos y sesgo (etapas 1 y 2) |
| `helm/charts/` | charts `phishing` (con PodMonitors, alertas y el CronJob de feeds) y `phishing-postgres` |
| `terraform/` | módulos del template y el entorno `envs/phishing` |
| `observability/` | valores del stack de Prometheus y Grafana, y el dashboard |
| `loadtest/` | pruebas de carga con k6 y sus resultados |
| `.github/workflows/` | `ci.yml` y `deploy.yml` |
| `docs/tfi/` | documentación del trabajo, reportes y capturas |

El repositorio se generó desde el [template de la cátedra](https://github.com/dpetrocelli/infra-cloud-template); su guía original está en [docs/README-template.md](docs/README-template.md).

## Documentación

| Etapa | Documento |
|---|---|
| 1 · Datos y sesgo | [01-datos-y-sesgo.md](docs/tfi/01-datos-y-sesgo.md) |
| 2 · Modelo | [02-modelo.md](docs/tfi/02-modelo.md) |
| 3 · API | [03-api.md](docs/tfi/03-api.md) |
| 4 · Base de datos | [04-base-de-datos.md](docs/tfi/04-base-de-datos.md) |
| 5 · Flujo de Certificate Transparency | [05-flujo.md](docs/tfi/05-flujo.md) |
| 6 · Contenedores y Kubernetes local | [06-contenedores.md](docs/tfi/06-contenedores.md) |
| 7 · GCP con Terraform | [07-gcp.md](docs/tfi/07-gcp.md) |
| 8 · CI/CD sin llaves | [08-cicd.md](docs/tfi/08-cicd.md) |
| 9 · Observabilidad y escalado | [09-observabilidad.md](docs/tfi/09-observabilidad.md) |
| 10 · Reentrenamiento continuo | [10-reentrenamiento.md](docs/tfi/10-reentrenamiento.md) |
| 11 · Pruebas y análisis | [11-pruebas.md](docs/tfi/11-pruebas.md) |

El avance por etapas está en [docs/tfi/tareas.md](docs/tfi/tareas.md).

## Datos y fuentes

- Prasad, A. & Chandra, S. (2024). *PhiUSIIL Phishing URL (Website)* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.1016/j.cose.2023.103545 — CC BY 4.0.
- Cisco Umbrella Popularity List (top 1 millón), dominios legítimos con subdominios.
- Tranco (Le Pochat et al., NDSS 2019), ranking de dominios usado como lista protegida.
- OpenPhish (feed comunitario) y Phishing.Database, etiquetas tardías de phishing.
- certstream-server-go (licencia MIT), servidor propio del stream de Certificate Transparency.
