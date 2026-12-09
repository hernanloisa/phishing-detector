# Etapa 8 · CI/CD sin llaves

## Qué hace cada workflow

    PR o push ──► test ──► build + prueba de humo ──► publish (solo push a main o tag vX.Y.Z)
                                                         │
                                                         ▼
                                     Artifact Registry: phishing:<sha completo>
                                                         │
                       Actions ▸ deploy ▸ Run workflow ──┘ (manual, solo desde main)
                                                         ▼
                                                  GKE ya prendido

| Workflow | Cuándo corre | Qué hace |
|---|---|---|
| `ci.yml` · `test` | cada PR y cada push | pytest de `app/`, `model/` y `phishing/`, con un PostgreSQL descartable al lado para que los tests de base de datos corran y no se salteen |
| `ci.yml` · `build` | después de `test` | `docker build` de las tres imágenes y prueba de humo de `/healthz` |
| `ci.yml` · `publish` | push a `main` o tag `vX.Y.Z` | construye y sube `phishing:<sha>` (y `:vX.Y.Z` si es un tag) |
| `deploy.yml` | a mano, desde `main` | `helm upgrade --install` de `phishing-postgres` y `phishing` en el cluster que ya está prendido |

**La prueba de humo de `phishing` espera un 503.** La imagen no trae el modelo: se monta (k3d) o se descarga del bucket al arrancar (GKE). Sin `MODEL_VERSION`, el servicio tiene que arrancar y negarse a responder (falla cerrado, ver `03-api.md`). Si respondiera 200 sin modelo, o no arrancara, el CI falla. Así cada PR prueba una regla del contrato y no solo que el contenedor levanta.

## Identidad sin llaves (Workload Identity Federation)

No hay ninguna clave JSON en GitHub. Cada corrida pide a GitHub un token OIDC de corta duración, GCP lo verifica contra el proveedor `phishing-github/github` y presta una cuenta de servicio por unos minutos. Todo está en `terraform/envs/phishing/ci.tf`.

| Pieza | Restricción |
|---|---|
| Proveedor del pool | `assertion.repository == 'hernanloisa/phishing-detector'`: un token de cualquier otro repositorio se rechaza, aunque conozca los nombres |
| `phishing-ci-publisher` | `artifactregistry.writer` **solo sobre el repositorio `phishing`**. Puede subir imágenes; no puede leer el bucket, ni tocar el cluster, ni otros repositorios |
| `phishing-ci-deployer` | `container.developer`: despliega en un cluster que existe, pero **no puede crearlo ni borrarlo**. Se presta **solo a corridas de `refs/heads/main`**: una rama no puede desplegar |

Las identidades de la cursada (`github-pool`, `ci-artifact-writer`, `ci-deployer`) quedan como estaban; el TFI usa las suyas.

### Variables del repositorio

Son identificadores, no secretos (Settings ▸ Secrets and variables ▸ Actions ▸ Variables). Sin el token que GitHub firma para este repositorio no sirven para nada. Los valores salen de `terraform output` en `terraform/envs/phishing`.

| Variable | Valor |
|---|---|
| `GCP_PROJECT_ID` | el proyecto |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | salida `github_workload_identity_provider` (nombre completo, con el número de proyecto) |
| `GCP_SERVICE_ACCOUNT` | salida `github_publisher_service_account` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | salida `github_deployer_service_account` |
| `AR_REPOSITORY` | `phishing` |
| `GKE_CLUSTER` | `phishing-gke` |

Mientras `GCP_PROJECT_ID` no exista, `publish` queda **salteado** (gris), no en rojo: un fork o un clon del template no falla por no tener GCP.

## Versiones: nunca `latest`

- **Imágenes**: el CI las etiqueta con el SHA completo del commit (`scripts/compute-tags.sh`) y, si es un tag, también con `vX.Y.Z`. El Makefile (`phishing-gke-push`) usa el SHA corto. Los dos identifican el mismo commit y `deploy.yml` acepta cualquiera de los dos.
- **Modelo**: `deploy.yml` exige una versión del registro con el formato `vAAAAMMDD_HHMMSS`.
- Para volver atrás se despliega el SHA anterior: la imagen sigue en Artifact Registry.

## Despliegue

    Actions ▸ deploy ▸ Run workflow ▸ rama main
      image_tag     = <sha que publicó ci.yml>
      model_version = v20261130_211552

Antes, desde la terminal: `make phishing-gke-on` (⚠️ cobra) y, la primera vez, `make phishing-gke-secrets`. Después: `make phishing-gke-off`.

`deploy.yml` **no** corre Terraform ni crea secretos, a propósito:

- **El cluster y su costo los maneja una persona.** Si el workflow pudiera crear el cluster, una corrida olvidada podría dejarlo prendido. Con el cluster apagado, el paso `get-gke-credentials` falla antes de tocar nada.
- **Ninguna contraseña pasa por GitHub.** Los secretos se generan al azar en la terminal (`openssl rand -hex`) y el workflow solo verifica que existan.

También usa `concurrency` para que dos despliegues no se pisen sobre los mismos releases de Helm.

**Límite conocido.** Un *environment* con aprobación manual (`required reviewers`) sería la compuerta natural antes de desplegar. GitHub lo ofrece gratis solo en repositorios públicos. Acá la compuerta es que el despliegue es manual y solo desde `main`, y que `main` solo cambia por PR.

## Costos

| Qué | Costo |
|---|---|
| Minutos de Actions | sin costo: gratis en repositorios públicos; el plan gratis incluye 2.000 min/mes en privados |
| Imágenes en Artifact Registry | dentro de los 0,5 GB gratis por mes (cada imagen pesa ~175 MB comprimida y comparten capas); por encima, USD 0,10 por GB por mes |
| Federación de identidades y cuentas de servicio | sin costo |
| Correr `deploy.yml` | el del cluster prendido (ver `07-gcp.md`) |

## Limpieza del template

Se sacaron las cargas del aula de blockchain, que el TFI no usa: `pow/`, `contracts/`, el chart y el Compose de Anvil, `observability/anvil-exporter/`, sus dashboards y ServiceMonitors, `docs/bc/` y el workflow `contracts.yml`. Quedan `app/` y `model/`, que el CI sigue probando y construyendo. Los módulos de Terraform de la cursada mencionan Anvil solo en descripciones de variables y no se tocaron.

## Política de limpieza de imágenes

Cada merge a `main` publica una imagen nueva de unos 130 MB. La imagen del CI se construye en otra máquina y solo comparte con las anteriores las capas de la imagen base. El primer merge llevó el repositorio de 175 a 306 MB. Sin límite, en pocos merges se pasarían los 0,5 GB gratis.

El repositorio `phishing` tiene una política de limpieza (`modules/artifact-registry`, activada con `cleanup_keep_recent = 5` en `envs/phishing`):

| Regla | Acción |
|---|---|
| `delete-older-than-7d` | borra las versiones de más de 7 días... |
| `keep-most-recent` | ...salvo las 5 más recientes, para tener siempre algo que desplegar o a qué volver |
| `keep-release-tags` | ...y salvo los tags `v*`, que no vencen nunca |

En Artifact Registry, si una versión cumple una regla de borrado y una de conservación, se conserva. La política es opcional en el módulo y viene desactivada (`cleanup_keep_recent = 0`), así los entornos de la cursada (`dev`, `prod`) no cambian. Cada push sube también un índice y un manifiesto de procedencia, que se cuentan como versiones. Por eso se verifica, pasados los 7 días, que la imagen desplegada siga ahí y se pueda descargar.

## Resultado: primer despliegue desde Actions (9/12/2026)

Circuito completo sin llaves: merge del PR #10 → `test` → `build` → `publish` de `phishing:7c943fded3825af150feb2d726456c09465e57c5` → `deploy` manual desde `main` con el modelo `v20261130_211552`.

| Verificación | Resultado |
|---|---|
| `helm history phishing` | revisión 1, `deployed`, instalada por el workflow (no desde la terminal) |
| Imagen de `phishing-api`, `phishing-consumer` y `phishing-enrich` | `phishing:7c943fd…`, el SHA exacto del merge |
| Réplicas | API 2/2; consumer, enrich y certstream 1/1 |
| `/healthz` | `{"status":"ok","model_version":"v20261130_211552"}`, modelo bajado del bucket con Workload Identity |

Sesión de unos 40 minutos con el cluster prendido; apagado con `make phishing-gke-off` (3 recursos destruidos, sin discos de GKE ni de PostgreSQL).

Dos tropiezos, los dos sin consecuencias:

- **Faltaba la variable `GKE_CLUSTER`.** El workflow se frenó en su primer control, con el mensaje `repository variable GKE_CLUSTER is empty`, antes de autenticarse o tocar el cluster. Es el comportamiento buscado: fallar temprano y con un mensaje claro.
- **`kubectl` dependía de Docker Desktop.** En WSL, `/usr/local/bin/kubectl` era un enlace a `/mnt/wsl/docker-desktop/...`, que solo existe con Docker Desktop abierto. Después de reiniciar, `make phishing-gke-secrets` falló hasta abrirlo. El cluster ya estaba creado, porque `gcloud` y Terraform no usan `kubectl`.
