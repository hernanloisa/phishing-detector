# Etapa 6 — Contenedores y Kubernetes local

El servicio pasa de correr con `uv run` a correr en contenedores, primero con Docker Compose y después en un cluster local de Kubernetes (k3d). Archivos: `phishing/Dockerfile`, `compose/docker-compose.phishing-app.yml` y los charts `helm/charts/phishing/` y `helm/charts/phishing-postgres/`.

## 1. Una sola imagen, el modelo afuera

**Una imagen para todos los procesos.** La API, el consumidor del flujo, el enriquecimiento DNS y la migración comparten el código. La imagen es una, y el comando decide qué corre (`python -m service.api`, `stream.consumer`, `stream.enrich` o `db.migrate`). Es una imagen que construir, versionar y escanear, en lugar de cuatro casi iguales. certstream-server-go usa su propia imagen publicada.

**El modelo no está en la imagen.** El template entrena el modelo al construir la imagen. Acá no se puede: el entrenamiento necesita el dataset, que no está en git (el CI no podría construirla), y cada modelo nuevo obligaría a una imagen nueva. La imagen tiene solo el código; el modelo es un dato que se monta en `/registry`, y `MODEL_VERSION` elige la versión. **Promover un modelo no requiere imagen nueva**, solo cambiar `model.version` (etapa 10). Lo mismo vale para la lista de dominios conocidos (`/data`).

**Decisiones del Dockerfile** (siguiendo las mejoras del `app/Dockerfile` del template):
- base con **versión exacta** (`python:3.12.16-slim`), para que el mismo Dockerfile dé siempre la misma imagen;
- **dependencias en una capa propia**, que se reutiliza mientras no cambie `requirements.txt`;
- **usuario sin privilegios** (uid 1000);
- `libgomp1`, la única librería de sistema, la que necesita LightGBM;
- **solo el código de producción**: sin `analysis/`, sin `tests/`;
- **sin `HEALTHCHECK`**: la misma imagen corre procesos sin `/healthz`. El chequeo se define por proceso (Compose y sondas de Kubernetes).

Tamaño: **763 MB en disco, 175 MB comprimida** (lo que se descarga). La mayor parte son pandas, scikit-learn y LightGBM.

La imagen se verificó dando **los mismos scores** que el código fuera del contenedor (0,0021 para `mail.google.com` y 0,9993 para `galicia-seguridad-login.xyz`).

## 2. Docker Compose: el servicio completo con un comando

`docker-compose.phishing-app.yml` se usa junto con el archivo de la base y certstream, y define el orden de arranque:

    postgres (healthy) -> migrate (aplica el esquema y termina) -> api (healthy) -> consumer
                                                                 -> enrich

Es un archivo aparte porque exige variables (`MODEL_VERSION`, `API_KEYS`): si estuvieran en el mismo archivo, cualquier comando de Compose las pediría, incluso para levantar solo la base. En el repo no queda **ninguna credencial**, ni siquiera de prueba: los ejemplos usan marcadores (`<local password>`, `<client>=<key>`).

## 3. Kubernetes: chart del servicio

| Recurso | Tipo | Detalle |
|---|---|---|
| `phishing-api` | Deployment + Service + HPA | sondas sobre `/healthz`; HPA por CPU (2 a 8 réplicas en GKE, 1 a 3 en k3d) |
| `phishing-migrate` | Job, hook de Helm `pre-install,pre-upgrade` | migra el esquema, registra las versiones del registro y **activa `model.version`**, antes de que cambie la API |
| `phishing-consumer` | Deployment, **1 réplica** | dos réplicas leerían el mismo flujo y evaluarían todo dos veces; escala la API que llama |
| `phishing-enrich` | Deployment | DNS a velocidad acotada |
| `phishing-certstream` | Deployment + Service interno | imagen de terceros con versión fija |
| `phishing-postgres` | StatefulSet + PVC (otro chart, etapa 4) | se instala antes |

- **`image.tag` y `model.version` son obligatorios** (`required`): sin ellos el chart no renderiza. La regla de nunca usar `latest` llega también al despliegue.
- **Secretos fuera de Helm**, generados al azar (`openssl rand -hex`). La `DATABASE_URL` se arma dentro del pod con la sustitución `$(POSTGRES_PASSWORD)` de Kubernetes. Se usa hex porque base64 genera caracteres (`/`, `+`, `=`) que rompen la URL.
- **El modelo en k3d** se lee de un directorio del nodo (`hostPath`, solo lectura), donde el cluster monta `registry/`. En GKE (etapa 7) se reemplaza por una descarga desde Cloud Storage.

## 4. Prueba en k3d

Con `make phishing-k3d-up phishing-k3d-secrets phishing-k3d-deploy MODEL_VERSION=v20261130_211552`:

- el Job de migración dejó `v20261130_211552` como **activa** en la base, sin intervención manual;
- los 4 Deployments y PostgreSQL quedaron en Running, con la API respondiendo los mismos scores;
- el flujo de CT corrió dentro del cluster y guardó 6.563 predicciones en el primer minuto;
- **el consumidor se recuperó solo**: arrancó antes de que certstream estuviera listo, recibió `ConnectionRefused` y reintentó a los 4, 8 y 16 s hasta conectarse, sin reiniciar el pod.

## 5. Limitaciones

- **`hostPath` sirve solo en local**: en un cluster real los nodos no tienen el registro. En GKE se descarga de Cloud Storage (etapa 7).
- **El disco de PostgreSQL en k3d es de 512 MiB**: el flujo lo llena en horas. Para pruebas largas hay que frenar el consumidor o ampliar el volumen.
- **El consumidor es una sola réplica**: si se reinicia, se pierden los certificados de esos segundos (ver `05-flujo.md`).
- **Sin NetworkPolicies todavía**: dentro del cluster, cualquier pod puede llegar a la base. Se puede restringir para que solo la API, el enriquecimiento y el Job accedan a ella.
- **Imagen grande para su función** (175 MB comprimida): se podría reducir quitando pandas del camino de predicción, a costa de reescribir el cálculo de features.
