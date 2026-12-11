---
title: "Detector de dominios de phishing — primera capa"
subtitle: "Trabajo Final Integrador · Infraestructura Tecnológica para Inteligencia Artificial"
author: "Hernán Esteban Loisa"
date: "Diciembre de 2026"
lang: es
toc: true
toc-depth: 2
numbersections: true
geometry: margin=2.5cm
fontsize: 11pt
---

# Resumen

Este trabajo construye la **primera capa** de un sistema de detección de phishing: un servicio que decide, mirando **solo el nombre de un dominio** y sin abrir la página, si conviene tratarlo como sospechoso. Lo consumen otros sistemas por API y, además, procesa en forma continua los dominios de los certificados TLS que se emiten en el mundo (Certificate Transparency, unos 5.000 nombres por segundo).

El modelo es un LightGBM entrenado sobre el dataset PhiUSIIL, corregido para eliminar los atajos que traía: el formato de las URLs legítimas y la ausencia de subdominios legítimos. En el test, agrupado por dominio registrable, alcanza una precisión de 0,891, un recall de 0,654 y un ROC-AUC de 0,884.

Sobre ese modelo se montó la infraestructura completa: API con autenticación y límite de tasa, PostgreSQL, el consumidor del flujo de CT, contenedores, Kubernetes local (k3d) y en la nube (GKE con Terraform), CI/CD sin llaves con OIDC, observabilidad con Prometheus y Grafana, autoescalado, un ciclo de reentrenamiento con champion/challenger y pruebas de carga.

Los resultados más relevantes:

| Qué | Resultado |
|---|---|
| Anticipación frente a OpenPhish | 9 de 9 dominios marcados antes que el feed, con una mediana de 15,5 horas |
| Champion/challenger | un challenger rechazado (perdía la mitad del phishing nuevo) y uno promovido |
| Consumer, después de perfilar y optimizar | CPU de 0,99 a 0,59 núcleos; p95 de los lotes de ~10 s a 0,53 s |
| API en GKE (3 réplicas, lotes de 500) | 8.433 dominios por segundo, sin errores |
| Costo | ~USD 0,07 por hora por nodo de GKE, solo mientras el cluster está prendido; el resto corrió en local sin costo |

El hallazgo central es que **el modelo no generaliza a la población real de Certificate Transparency**: marca alrededor del 40% de los dominios nuevos. Los feeds públicos de phishing permiten medir y reentrenar con seguridad, pero no alcanzan para corregir esa deriva: los negativos disponibles traen demasiado phishing sin reportar. El sistema lo detecta, lo mide y evita promover un modelo peor, pero la corrección de fondo necesita negativos confiables, que se identifican con semanas de observación.

El código, la documentación de cada etapa y los resultados están en el repositorio: https://github.com/hernanloisa/phishing-detector

# Problema y alcance

## Qué es una primera capa

El phishing se detecta en capas. La **primera** decide rápido y barato, con poca información; la **segunda** analiza a fondo lo que la primera marcó: el contenido de la página, los formularios y las redirecciones. Este trabajo construye la primera:

- analiza **el hostname**, sin visitar la página;
- responde en milisegundos y escala a miles de dominios por segundo;
- devuelve un **score** (probabilidad) y no solo un veredicto, para que cada cliente elija su umbral según cuánto le cuesta una falsa alarma.

Sus clientes son otros sistemas: filtros de correo, extensiones del navegador, bots, y el propio consumidor del flujo de dominios nuevos.

## Qué quedó fuera del alcance

| Fuera del alcance | Por qué |
|---|---|
| Contenido de la página | es la segunda capa |
| Antigüedad del dominio (RDAP/WHOIS) | los registros permiten pocas consultas por minuto, lejos del volumen del flujo |
| Lista diaria de dominios recién registrados | las fuentes son pagas o restrictivas; Certificate Transparency cumple esa función con minutos de demora |
| Phishing alojado en plataformas legítimas (por ejemplo, un documento compartido de Google) | a nivel de nombre es indistinguible del uso legítimo |

## Etapas

El trabajo se hizo en 12 etapas, cada una en su rama y con su Pull Request. Cada etapa tiene un documento en `docs/tfi/` con sus decisiones y números; este informe los resume.

| Etapa | Tema |
|---|---|
| 1 y 2 | datos, sesgos y modelo |
| 3 a 5 | API, base de datos y flujo de Certificate Transparency |
| 6 a 8 | contenedores, infraestructura en GCP y CI/CD |
| 9 a 11 | observabilidad, reentrenamiento y pruebas |
| 12 | documentación e informe |

# Arquitectura

![Arquitectura del sistema](img/12-arquitectura.png)

Todos los procesos usan **la misma imagen** y **el mismo chart de Helm**, en k3d (local) o en GKE (nube). Lo que cambia entre ambientes son unos pocos valores: de dónde se lee el modelo (un directorio del nodo o un bucket) y los límites de escalado.

| Componente | Qué hace |
|---|---|
| **API** (FastAPI) | `POST /v1/check` con lotes de hasta 1.000 dominios. Autenticación por API key de cada cliente, límite de tasa por cliente, métricas Prometheus. Escala con un HPA por CPU |
| **certstream** | instancia propia de certstream-server-go, que lee los logs públicos de Certificate Transparency y publica los nombres por WebSocket |
| **consumer** | limpia y filtra el flujo (repetidos y dominios conocidos), y manda a la API lotes de hasta 500 |
| **PostgreSQL** | predicciones, versiones del modelo, entrenamientos y etiquetas tardías. Nunca bloquea a la API |
| **enrich** | consulta DNS (A, AAAA y MX) de los dominios marcados, a velocidad acotada |
| **feeds** | CronJob que trae etiquetas de phishing confirmadas por fuentes públicas, cada 6 horas |
| **Registro de modelos** | cada versión es una carpeta `vAAAAMMDD_HHMMSS` con el modelo y su metadata; en la nube vive en un bucket |
| **Prometheus y Grafana** | métricas de todos los procesos, un dashboard y 11 alertas |

Tres principios atraviesan el diseño:

- **Nunca `latest`.** Las imágenes llevan el SHA del commit y los modelos una versión fija. Dos réplicas nunca sirven cosas distintas sin que se sepa.
- **Falla cerrada en el servicio.** Sin modelo, la API responde 503; sin claves configuradas, rechaza todo. Nunca devuelve un score inventado.
- **Sin credenciales en el repositorio.** Las contraseñas se generan al azar dentro del cluster, y el acceso a GCP desde el CI y desde los pods es sin llaves (OIDC y Workload Identity).

# Datos y modelo

## El dataset y sus atajos

Se usó el **PhiUSIIL Phishing URL Dataset** (Prasad y Chandra, 2024): 235.795 URLs, 134.850 legítimas y 100.945 de phishing.

**El formato delataba la clase.** El 100% de las URLs legítimas estaba escrito como `https://www.dominio`, sin ruta, contra el 1,03% del phishing. Un modelo que solo ve el formato (https, www, ruta, query), sin mirar el dominio, llegaba al **99,50% de accuracy**. La prueba de invariancia mostró el costo: al reescribir sitios legítimos sin `www` o con una página interna, ese modelo marcaba el **100%** como phishing.

**Decisión: la unidad de análisis es el hostname normalizado.** Toda entrada se reduce a su hostname sin `www`: se descartan el esquema, el puerto, la ruta y la query. Eso elimina el atajo por construcción y coincide con lo que traen las fuentes de la primera capa: los certificados nuevos traen nombres, no URLs. Se verificó con 10.000 variantes de escritura de sitios legítimos: las 10.000 se normalizan al mismo hostname.

**Otros dos sesgos venían de cómo se eligieron las URLs legítimas**, tomadas de un ranking de sitios populares:

- **Subdominios.** Las legítimas tenían 0,03 subdominios en promedio, contra 0,42 del phishing. Un modelo que solo cuenta subdominios acertaba 9 de cada 10 veces que decía "phishing", y marcaba como phishing el 99,99% de los sitios legítimos con `mail.`, `ayuda.` o `campus.` adelante.
- **Hosting gratuito.** `web.app`, `firebaseapp.com` o `repl.co` aparecían solo en phishing.

**Corrección con Cisco Umbrella.** Se sumaron subdominios legítimos reales de la lista Umbrella (el millón de nombres más consultados en el DNS de Cisco), con reglas para no crear atajos nuevos: solo subdominios de dominios que ya eran legítimos en PhiUSIIL, como máximo 5 por dominio, y sin filtrar por la forma del nombre. En una segunda ronda se agregaron subdominios de 455 dominios de marca, porque casi todo nombre con marca era phishing. Los legítimos con subdominio pasaron del 2,81% al 15,3%.

Para el hosting gratuito no hubo fuente de corrección. Se trató en el diseño de las features: el TLD es solo la última etiqueta del sufijo (`app`, no `web.app`).

**Limpieza.** Deduplicación por hostname, descarte de 58 hostnames con las dos etiquetas y marca de los dominios registrables que aparecen en ambas clases. El dataset final tiene **238.872 hostnames**, con un 35,25% de phishing.

## Features y evaluación

El modelo ve **16 features léxicas** del hostname: longitudes, cantidad de subdominios, guiones y dígitos, proporción de vocales, entropía, palabras sospechosas (login, verify, secure…), presencia de una marca fuera de su dominio oficial, punycode, IP y el TLD.

La evaluación está pensada para medir generalización a dominios **nunca vistos**:

- **Split agrupado por dominio registrable**: todos los hostnames de un mismo dominio quedan del mismo lado (80/20, semilla 42).
- **Validación cruzada de 5 particiones**, también agrupada, para elegir hiperparámetros. El test se usa solo al final.
- **36 casos de control fijos**, excluidos del entrenamiento: subdominios legítimos reales (`mail.google.com`, `auth.afip.gob.ar`…), dominios legítimos y patrones de phishing. **Un modelo que marca como phishing la mitad o más de los subdominios legítimos no se acepta, aunque tenga mejor F1.**

Esa regla funcionó en la práctica. En la primera ronda, Random Forest tuvo mejor F1 que la regresión logística pero falló los controles de subdominios, y eso motivó la segunda corrección de datos.

## Comparación y elección

| Modelo | F1 | Recall | Precisión | ROC-AUC | Tamaño | Controles |
|---|---|---|---|---|---|---|
| Regresión logística | 0,7353 | 0,6317 | 0,8795 | 0,8697 | 16,7 KB | 36/36 |
| Random Forest | 0,7485 | 0,6533 | 0,8760 | 0,8720 | 54 MB | 36/36 |
| **LightGBM** | **0,7545** | **0,6541** | **0,8913** | **0,8837** | **1 MB** | **36/36** |

Se eligió **LightGBM**: es el mejor en todas las métricas, pesa 1 MB contra 54 MB de Random Forest (importa para la imagen y el arranque de cada réplica) y entrena en 6,5 segundos, lo que abarata el reentrenamiento.

![Importancia de las features (LightGBM)](reportes/figs/02_importancia.png)

**Qué aprendió.** Dos features concentran dos tercios de la importancia: el TLD (33,8%) y la cantidad de dígitos (32,7%). La ablación confirmó que aportan información distinta: sacar las dos baja el F1 en 0,21, más que la suma de sacarlas por separado (0,18). Lo que se pierde es recall, no precisión. Son señales **fáciles de cambiar para un atacante y que varían con el tiempo**, lo que justifica el reentrenamiento periódico.

**Límites del modelo:**

- **Techo de recall de ~65%** con los tres algoritmos. El límite es la señal disponible, no el algoritmo: muchos dominios de phishing tienen nombres comunes que, sin ver la página, no se distinguen de un comercio real.
- **Casos difíciles**: cuando el mismo dominio registrable tiene subdominios legítimos y de phishing, el recall cae al 13%.
- **Umbral**: la API devuelve el score, y cada cliente elige su umbral. Con 0,40 se obtiene el mejor F1 (0,7570); con 0,25, el recall sube al 77% a costa de muchas más falsas alarmas.

# La API

El servicio lo consumen otros sistemas, así que su interfaz es un **contrato** versionado en la ruta (`/v1`): no cambia sin cambiar la versión. Se documenta solo en `/openapi.json` y se puede probar en `/docs`.

| Método y ruta | Autenticación | Para qué |
|---|---|---|
| `POST /v1/check` | API key | verificar un lote de 1 a 1.000 dominios |
| `GET /v1/versions` | API key | versión activa del modelo y sus métricas |
| `GET /healthz` | no | 200 con el modelo cargado, 503 si no |
| `GET /metrics` | no | métricas Prometheus |

**Entrada de `POST /v1/check`.** Un JSON con `domains`, de 1 a 1.000 elementos de hasta 2.048 caracteres, y `threshold`, opcional, entre 0 y 1 (si no viene, 0,5). Cada elemento puede ser un dominio o una URL completa: el servicio la normaliza igual que en el entrenamiento (saca esquema, `www`, puerto, ruta y usuario).

```bash
curl -s -X POST http://localhost:8080/v1/check \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"domains": ["mail.google.com", "galicia-seguridad-login.xyz",
                   "https://mercadolibre.com.ar/ofertas", "no es un dominio"],
       "threshold": 0.5}'
```

**Salida (200).** Respuesta real del modelo `v20261130_211552`:

```json
{
  "model_version": "v20261130_211552",
  "threshold": 0.5,
  "summary": {"checked": 4, "phishing": 1, "legitimate": 2, "errors": 1},
  "results": [
    {"input": "mail.google.com", "hostname": "mail.google.com",
     "registrable_domain": "google.com", "score": 0.0021, "is_phishing": false},
    {"input": "galicia-seguridad-login.xyz", "hostname": "galicia-seguridad-login.xyz",
     "registrable_domain": "galicia-seguridad-login.xyz", "score": 0.9993,
     "is_phishing": true},
    {"input": "https://mercadolibre.com.ar/ofertas", "hostname": "mercadolibre.com.ar",
     "registrable_domain": "mercadolibre.com.ar", "score": 0.1507, "is_phishing": false},
    {"input": "no es un dominio",
     "error": "invalid domain: not a valid hostname: 'no es un dominio'"}
  ]
}
```

La respuesta trae **un resultado por dominio, en el mismo orden** en que llegaron. `score` es la probabilidad de phishing y `is_phishing` es solo `score >= threshold`: el cliente recibe el score para poder elegir su propio umbral. Un dominio inválido no hace fallar el lote: vuelve con `error` y sin score, y el resto se procesa. `model_version` dice qué modelo contestó, para poder auditar una decisión después.

Los otros endpoints: `GET /v1/versions` devuelve la versión activa con sus métricas de test y las versiones disponibles; `GET /metrics`, el texto de Prometheus, y `GET /healthz` responde:

```json
{"status": "ok", "model_version": "v20261130_211552"}
```

| Código | Cuándo | Qué hace el cliente |
|---|---|---|
| 401 | falta `X-API-Key` o es inválida | revisar la configuración; no reintentar |
| 413 | más de 1.000 dominios | partir el lote |
| 422 | lista vacía, `threshold` fuera de 0–1, campo mal escrito o un elemento de más de 2.048 caracteres | corregir el pedido; no reintentar |
| 429 | se superó el límite de dominios por minuto | esperar lo que indica `Retry-After` y reintentar |
| 503 | el modelo no está cargado | reintentar más tarde, con espera creciente |

Los errores devuelven `{"detail": "..."}` con el motivo.

**Seguridad y uso:**

- **Una API key por cliente**, en el header `X-API-Key`. Así el uso de cada uno se ve por separado en las métricas y se puede revocar una key sin afectar a los demás. Las keys vienen de un Secret de Kubernetes y se comparan en tiempo constante.
- **Límite de tasa por cliente, contado en dominios** y no en pedidos (token bucket). Al superarlo responde 429 con `Retry-After`. El contador vive en cada réplica: con N réplicas, un cliente puede llegar a N veces el límite. Un límite global requiere un Ingress o un almacén compartido.

**Política ante fallas.** El servicio **falla cerrado**: sin modelo responde 503, sin keys configuradas rechaza todo y nunca devuelve un score inventado. Qué hace **cada cliente** cuando el servicio no responde depende de cuánto le cuesta cada error: un filtro de correo o una extensión deberían dejar pasar y verificar después (*fail-open*), porque bloquear todo durante una caída cuesta más; un proceso de alto riesgo, como aprobar un pago hacia un dominio, debería frenar (*fail-closed*). El consumidor del flujo reintenta con espera creciente y memoria acotada.

**Versiones del modelo.** El servicio carga **una versión explícita** (`MODEL_VERSION`) y se niega a arrancar sin ella: no existe `latest`. Cambiar la versión es un rollout de todas las réplicas, nunca un cambio en caliente de una sola. El diseño de la etapa 3 preveía que ese cambio fuera un commit en los valores del despliegue; en el trabajo se implementó como un comando (`make phishing-model-activate`) que aplica la versión con Helm. Llevarlo a un flujo totalmente declarativo, donde el cambio pase por un Pull Request, queda como mejora.

# Base de datos

PostgreSQL guarda cada verificación, las versiones del modelo, los entrenamientos y las etiquetas que llegan después.

| Tabla | Contenido |
|---|---|
| `model_versions` | cada versión: algoritmo, dataset con su hash, métricas, controles y estado. La base impone **a lo sumo una versión activa** |
| `training_runs` | cada entrenamiento, también los rechazados, con el motivo |
| `predictions` | cada dominio verificado: fecha, origen (`api` o `stream`), cliente, versión, score, umbral y veredicto |
| `late_labels` | etiquetas tardías de los feeds de phishing |
| vista `anticipation` | cuánto antes marcamos un dominio que después publicó un feed |

**Privacidad:** se guarda el hostname normalizado, **nunca la URL** que mandó el cliente, porque las rutas y los parámetros pueden traer datos personales o tokens. Hay un test que lo verifica.

**La base no puede tirar el servicio.** La API escribe **después de responder**, en segundo plano. Si la escritura falla, la API sigue respondiendo y cuenta el error en una métrica. `/healthz` no consulta la base: si lo hiciera, una caída de PostgreSQL sacaría a todas las réplicas del balanceador. Se probó frenando PostgreSQL con la API corriendo: respondió normalmente y, al volver la base, el pool reconectó solo. El costo es que, si un pod se cae justo después de responder, ese lote no queda guardado.

**Esquema y despliegue.** El esquema es idempotente y lo aplica un Job de Kubernetes con un *advisory lock*, nunca la API al arrancar, para que varias réplicas no compitan. La base corre como **StatefulSet con un disco persistente**, una sola réplica, contraseña en un Secret generado al azar y Service solo interno. La misma imagen (`postgres:18.7-alpine`) se usa en Docker Compose, en el CI y en el cluster.

# El flujo de Certificate Transparency

Cada certificado TLS que se emite se publica en logs públicos de **Certificate Transparency**. Un sitio de phishing casi siempre usa HTTPS, así que su certificado aparece minutos después de crearse, muchas veces antes de que se use en una campaña. Es la fuente de dominios nuevos de la primera capa.

Los logs se leen con **certstream-server-go**, un proyecto de código abierto de terceros (licencia MIT), pero **la instancia es propia**: corre en nuestra infraestructura con versión fija. Se descartó el servicio público equivalente porque tuvo caídas largas sin respuesta del mantenedor y sería un punto único de falla fuera de nuestro control.

**Volumen medido:** unos **5.200 nombres por segundo**. Cada hostname llega en promedio 3,1 veces, porque el mismo certificado se publica en varios logs.

**El consumidor** lee el WebSocket, limpia los nombres, saltea los dominios registrables conocidos (lista Umbrella) y evalúa **una vez por dominio registrable** en una ventana de minutos. Los filtros bajan la carga a la API a menos de un quinto. Manda lotes de hasta 500 con su propia API key, reintenta con espera creciente ante 429 o 5xx y **nunca bloquea la lectura**: si la cola se llena, descarta y cuenta. Se guardan todos los dominios marcados y una muestra al azar de los demás.

**El hallazgo central del trabajo** apareció acá. Con el stream real, el modelo marcó como phishing el **58%** de los dominios nuevos y, con los filtros, el **40%**: unos 380 por segundo. Los más marcados eran infraestructura de grandes empresas con nombres de máquina (hashes y dígitos) y plataformas de desarrollo. Subir el umbral no alcanza: aun con 0,99, un tercio saldría marcado. La causa es un **cambio de distribución**: en PhiUSIIL, un nombre con dígitos o con un TLD poco común es casi siempre phishing; en Certificate Transparency es lo normal. Las métricas del test **no describen el comportamiento en producción**, y eso motivó el ciclo de reentrenamiento.

Un proceso aparte (**enrich**) consulta el DNS de los dominios marcados, a velocidad acotada para no saturar los resolvers: si el nombre resuelve y si el dominio recibe correo. En una prueba, el 66% resolvía y el 26% tenía servidor de correo.

# Contenedores y Kubernetes local

**Una sola imagen para todos los procesos.** La API, el consumidor, el enriquecimiento, la migración y la ingesta de feeds comparten el código; el comando decide qué corre. Es una imagen para construir, versionar y escanear, en lugar de cinco casi iguales.

**El modelo no está en la imagen.** Se monta en `/registry` (k3d) o se descarga del bucket al arrancar (GKE), y `MODEL_VERSION` elige la versión. **Promover un modelo no requiere una imagen nueva.**

El Dockerfile usa una base con versión exacta, las dependencias en una capa propia, un usuario sin privilegios y solo el código de producción. La imagen pesa **175 MB comprimida**, casi todo pandas, scikit-learn y LightGBM. Se verificó que da **los mismos scores** que el código fuera del contenedor.

**El chart de Helm** despliega la API (Deployment, Service y HPA), el Job de migración, el consumidor (1 réplica a propósito), el enriquecimiento, certstream y el CronJob de feeds. PostgreSQL va en un chart aparte. La versión de la imagen y la del modelo son **obligatorias**: sin ellas, el chart no se genera. Los secretos se crean aparte, al azar, nunca en git.

En k3d se verificó que el Job de migración activa el modelo sin intervención manual y que **el consumidor se recupera solo**: arrancó antes que certstream, recibió conexiones rechazadas y reintentó hasta conectarse, sin reiniciar el pod.

# Infraestructura en GCP

Terraform crea todo el ambiente reutilizando los módulos del template de la cátedra (red, Artifact Registry y GKE) y suma lo propio del caso:

| Recurso | Detalle |
|---|---|
| Red | VPC y subred propias |
| Artifact Registry | repositorio `phishing`, con política de limpieza (conserva las 5 versiones más recientes y los tags `v*`) |
| Bucket del registro de modelos | acceso público bloqueado y versionado de objetos |
| Cuenta `phishing-runtime` | solo lectura del bucket |
| Presupuesto | USD 20 por mes, con avisos al 50, 90 y 100% |
| **Cluster GKE** | zonal, nodos `e2-standard-2`, de 1 a 3 nodos, **solo cuando se lo prende** (`enable_gke=true`) |

**Identidad sin llaves (Workload Identity).** Los pods leen el bucket sin ninguna clave guardada: la cuenta de Kubernetes `default/phishing` actúa como la cuenta de Google `phishing-runtime`. Un contenedor de inicio pide un token de corta duración con la identidad del pod y descarga **solo** la versión del modelo pedida, escribiendo a un archivo temporal para que una descarga cortada nunca deje un modelo a medias.

![Cluster de GKE creado por Terraform](img/12-gke-cluster.png)

**Infraestructura efímera.** El cluster se crea para trabajar y se destruye al terminar, con un comando cada vez (`make phishing-gke-on` y `make phishing-gke-off`). El apagado también borra el disco de PostgreSQL, que de otro modo quedaría huérfano y cobrando. Todo lo importante vive fuera del cluster: la infraestructura y el despliegue en git, la imagen en Artifact Registry y los modelos en el bucket. Recrear el ambiente lleva unos 15 minutos, y poder hacerlo **prueba que es reproducible**.

![Workloads del servicio corriendo en GKE](img/12-gke-workloads.png)

# CI/CD sin llaves

| Workflow | Cuándo | Qué hace |
|---|---|---|
| `ci.yml` · test | cada PR y cada push | tests con un PostgreSQL descartable, para que los de base de datos corran y no se salteen |
| `ci.yml` · build | después de test | construye la imagen y hace una prueba de humo |
| `ci.yml` · publish | push a `main` o tag `vX.Y.Z` | publica `phishing:<sha completo>` en Artifact Registry |
| `deploy.yml` | a mano, solo desde `main` | despliega una imagen y un modelo en el cluster ya prendido |

![El pipeline de CI: tests, build y publicación](img/12-github-ci.png)

**La prueba de humo espera un 503.** La imagen no trae modelo; sin `MODEL_VERSION`, el servicio tiene que arrancar y **negarse a responder**. Si respondiera 200 sin modelo, el CI falla. Así cada PR verifica una regla del contrato, no solo que el contenedor levanta.

![La prueba de humo verifica que el servicio falla cerrado](img/12-github-smoke.png)

**Identidad sin llaves (Workload Identity Federation).** No hay ninguna clave en GitHub. Cada corrida pide un token OIDC de corta duración, y GCP lo acepta **solo si viene de este repositorio**. Hay dos cuentas, cada una con lo mínimo:

- `phishing-ci-publisher` solo puede subir imágenes al repositorio `phishing`;
- `phishing-ci-deployer` puede desplegar en un cluster que existe, pero no crearlo ni borrarlo, y se presta **solo a corridas de la rama `main`**.

![El proveedor de identidad acepta solo tokens de este repositorio](img/12-gcp-wif.png)

**El despliegue no crea infraestructura ni secretos.** El cluster, y su costo, los maneja una persona; las contraseñas nunca pasan por GitHub. El workflow verifica que el cluster esté prendido y que los secretos existan, y falla temprano y con un mensaje claro si falta algo. En la práctica pasó: la primera corrida se frenó por una variable faltante, antes de tocar nada.

![Resumen de un despliegue en GKE desde GitHub Actions](img/12-gke-deploy.png)

# Despliegue reproducible

Todo el ambiente se recrea desde el repositorio. Lo único que no está en git son la configuración con datos de la cuenta (`phishing.tfvars` y `backend.hcl`, con ejemplos en `terraform/envs/phishing/`) y los secretos, que se generan al azar en cada despliegue. `make help` lista todos los atajos.

**Requisitos.** Docker, k3d, kubectl, Helm y uv. Para la nube, además, gcloud, Terraform y un proyecto de GCP con facturación.

**1. El modelo.** El registro de versiones no está en git. Se genera entrenando (con el dataset en `data/`) o se baja del bucket:

```bash
gcloud storage rsync -r gs://<proyecto>-phishing-registry/registry registry
```

**2. En local, con k3d (sin costo):**

```bash
make test-phishing                    # la suite de tests
make phishing-k3d-up                  # cluster local con el registro montado
make phishing-k3d-secrets             # secretos al azar, solo en el cluster
make phishing-k3d-deploy MODEL_VERSION=v20261210_182856
make phishing-obs-up                  # Prometheus, Grafana y el dashboard
```

**3. Verificar** que la API responde con el modelo pedido:

```bash
kubectl port-forward deploy/phishing-api 8080:8080 &
curl -s http://localhost:8080/healthz
```

**4. En GKE (cobra mientras el cluster está prendido).** La primera vez se aplica Terraform en `terraform/envs/phishing` con el cluster apagado: crea la red, el bucket, Artifact Registry, las identidades sin llaves y el presupuesto, que no tienen costo apreciable. Después se cargan en el repositorio de GitHub las variables que usan los workflows (proyecto, proveedor de identidad y cuentas de servicio). Cada sesión de trabajo es:

```bash
make phishing-gke-on                  # Terraform crea el cluster (unos 10 minutos)
make phishing-gke-secrets             # secretos al azar en el cluster
# GitHub: Actions → deploy → Run workflow, con image_tag (el SHA que publicó ci)
#         y model_version (por ejemplo v20261210_182856)
make phishing-gke-off                 # destruye el cluster y el disco de PostgreSQL
```

El apagado termina verificando que no quedan clusters ni discos del proyecto. En local, `k3d cluster stop phishing` libera la notebook sin borrar nada.

# Observabilidad y escalado

**Métricas.** La API, el consumidor y el enriquecimiento exponen métricas Prometheus: pedidos por cliente, dominios por veredicto, latencia, distribución de scores, versión del modelo, escrituras a la base, cola y descartes del stream, consultas DNS. Se recolectan con **PodMonitors** que viajan dentro del chart: el consumidor y el enriquecimiento no tienen Service porque nadie los llama, y un PodMonitor los encuentra por la etiqueta del pod. Si el cluster no tiene el stack de Prometheus, el chart se instala igual, sin esos recursos.

**Alertas del caso.** Once reglas, validadas con `promtool`, con umbrales configurables:

| Grupo | Alertas |
|---|---|
| Stream | el stream calló, el consumidor no está, se pierden dominios, la API falla vista desde el consumidor, el consumidor satura su CPU |
| API | latencia alta, errores del modelo, fallas al escribir en la base, el HPA llegó al máximo de réplicas |
| Etiquetas | 13 horas sin una ingesta de feeds exitosa |
| Modelo | el porcentaje de dominios marcados supera lo esperado (deriva) |

Los errores 5xx de la API se miden **desde el cliente**, porque la API no cuenta sus propias caídas. Las alertas se evalúan y se ven en Prometheus y Grafana; enviarlas por mail o chat requiere activar Alertmanager, que en el stack de la cátedra está apagado.

![Dashboard del servicio en Grafana: bloque de la API](img/12-grafana-api.png)

**Escalado.** La API escala con un HPA por CPU (de 2 a 8 réplicas en GKE). El consumidor y el enriquecimiento quedan en **una réplica a propósito**: dos consumidores leerían el mismo stream y revisarían todo dos veces, y dos enriquecedores duplicarían las consultas DNS. En k3d, con el stream real, el HPA llevó la API al máximo y la alerta `PhishingApiAtMaxReplicas` se disparó: avisa que falta capacidad antes de que se pierdan dominios.

**Un hallazgo de la observabilidad.** El consumidor medía una latencia de ~10 s por lote, mientras la API medía ~300 ms para los mismos pedidos. La primera sospecha (la API limitada por CPU) se descartó con los datos: la API estaba casi ociosa. El consumidor usaba **un núcleo entero**: es un solo proceso de Python, y con el bucle de eventos saturado leía tarde las respuestas y no contestaba a tiempo los *ping* del WebSocket. Escalar no servía; había que optimizarlo, y se hizo en la etapa de pruebas.

# Reentrenamiento continuo

**Etiquetas tardías.** Un CronJob trae cada 6 horas dominios de phishing confirmados por fuentes públicas (OpenPhish y Phishing.Database) y guarda la primera vez que los vio. La ingesta tiene **protección contra datos falsos**: solo hostnames válidos; nunca un dominio cuyo registrable esté en el top 10.000 de Tranco (plataformas masivas: un feed que las lista está equivocado o abusado); un feed casi vacío se considera roto; y una avalancha repentina aborta la corrida para esa fuente. La primera carga, 368.924 dominios, quedó marcada como *baseline*: esos dominios se publicaron antes de que empezáramos a mirar, y no cuentan para la anticipación.

**Anticipación.** Con las primeras etiquetas frescas, **9 de 9** dominios que el stream había marcado fueron publicados después por OpenPhish, con una mediana de **15,5 horas** de ventaja. Es una muestra chica, y la ventaja real está entre 6,5 y 15,5 horas, porque el CronJob no corrió mientras la máquina estaba suspendida.

**Champion/challenger.** El challenger se entrena con el **mismo algoritmo e hiperparámetros** que el modelo activo (solo cambian los datos), sobre el dataset base más dominios de Certificate Transparency: positivos de los feeds y negativos del stream. Después **los dos se evalúan sobre datos que ninguno vio**: la población original, los dominios de CT y las etiquetas que los feeds publicaron **después** del corte de datos. Solo se promueve si mejora en CT sin perder recall en los otros dos segmentos y pasa los casos de control.

| Competencia | Población original (recall) | CT (precisión promedio) | Etiquetas frescas (recall) | Decisión |
|---|---|---|---|---|
| 1: negativos con la mezcla real del stream | 0,789 → 0,776 | 0,717 → **0,864** | 0,930 → **0,435** | **rechazado** |
| 2: negativos solo no marcados | 0,779 → 0,781 | 0,919 → 0,930 | 0,930 → 0,937 | **promovido** |

La primera competencia es el resultado más importante de la etapa. En CT el challenger parecía mucho mejor, pero **perdía la mitad del phishing nuevo**. Los negativos tomados de dominios que nadie reportó incluían mucho phishing sin reportar (los feeds cubren una fracción mínima: de cientos de miles de dominios marcados del stream, solo 41 figuraban en un feed), y el modelo aprendió a dejar de marcarlo. El test de CT tenía el mismo sesgo; **solo las etiquetas frescas, de una fuente independiente y posteriores en el tiempo, lo mostraron**. Sin esa evaluación, se habría promovido un modelo peor.

El segundo challenger se promovió y se desplegó, y el **rollback** se probó en los dos sentidos: cada cambio de versión tardó unos dos minutos, con un solo comando. Pero en producción **la deriva no bajó**: el modelo nuevo marcó el 40,8% del stream contra el 39,8% del anterior. Para que el modelo marque menos dominios de CT hay que enseñarle cuáles son legítimos, y los únicos ejemplos disponibles traen demasiado phishing sin reportar.

# Pruebas y análisis

## El consumidor: perfilado y optimización

Un perfilado con `py-spy` mostró que el 40% de la CPU se iba en **normalizar cada nombre recibido**, incluso los que después se descartaban: parsear como URL, calcular el dominio registrable y probar si era una IP lanzando y atrapando una excepción por cada nombre. Se agregaron una **caché acotada** de nombre a dominio registrable (Certificate Transparency repite muchísimo) y un **atajo** para descartar rápido que un nombre con letras sea una IP. El comportamiento no cambió: los tests existentes pasan igual.

| Métrica, con el stream real | Antes | Después |
|---|---|---|
| CPU del consumidor | 0,99 núcleos (saturado) | **0,59 núcleos** |
| p95 de los lotes enviados a la API | ~10 s, con timeouts | **0,53 s** |
| Reconexiones del WebSocket en 10 minutos | frecuentes | 0 |

## La API bajo carga

La carga la generó **k6 dentro del cluster**, para que el Service la repartiera entre todas las réplicas (con un *port-forward* iría toda a un pod). Se fijaron las réplicas con el HPA apagado y se midió 60 segundos por cada nivel de concurrencia, con lotes de 10 dominios reales. En las 28 combinaciones medidas **no hubo ningún error**.

Pedidos por segundo y, entre paréntesis, la latencia p95, con lotes de 10 dominios:

| GKE | 1 cliente | 2 clientes | 5 clientes | 10 clientes |
|---|---|---|---|---|
| **1 réplica** | 26,5 (74 ms) | 25,5 (146 ms) | 24,8 (321 ms) | 23,7 (608 ms) |
| **3 réplicas** | 26,8 (64 ms) | 28,8 (119 ms) | 92,1 (144 ms) | 91,4 (259 ms) |
| **5 réplicas** | 54,4 (22 ms) | 79,0 (50 ms) | 91,6 (194 ms) | 94,3 (203 ms) |

| k3d (notebook) | 1 cliente | 2 clientes | 5 clientes | 10 clientes |
|---|---|---|---|---|
| **1 réplica** | 7,4 (307 ms) | 6,6 (605 ms) | 6,4 (1.477 ms) | 7,3 (2.364 ms) |
| **3 réplicas** | 10,5 (175 ms) | 11,1 (318 ms) | 17,4 (554 ms) | 26,2 (757 ms) |
| **5 réplicas** | 9,3 (230 ms) | 17,6 (237 ms) | 25,3 (463 ms) | 30,3 (720 ms) |

- **Una réplica atiende de a un pedido por vez.** Con una sola, el throughput queda fijo entre 24 y 27 pedidos por segundo haya 1 o 10 clientes, y el p95 crece en proporción, de 74 a 608 ms. Cuadra con la ley de Little: 10 pedidos en vuelo ÷ 23,7 por segundo = 0,42 s, y la mediana medida fue 0,40 s. **Escalan las réplicas, no la concurrencia dentro de un pod.**
- **Con pocos clientes, sumar réplicas no alcanza.** Cada cliente espera la respuesta antes de mandar el pedido siguiente, así que su ritmo lo fija la latencia: con 1 cliente y una mediana de 31 ms, el techo es ~32 pedidos por segundo, tenga el servicio 1 o 3 réplicas. Con 2 clientes y 3 réplicas tampoco mejora: el Service reparte **por conexión**, no por pedido, y lo más probable es que las dos conexiones hayan caído en el mismo pod. Recién con 5 clientes las 3 réplicas trabajan a la vez y el throughput se multiplica por 3,7 (92 contra 25).
- **Con 5 réplicas y pocos clientes cada pedido fue más rápido** (mediana de 17 ms contra 31 ms), y por eso 1 y 2 clientes rinden más. La causa más probable es menos competencia por CPU en el nodo durante esas corridas; no se aisló.
- **Con 5 y 10 clientes, de 3 a 5 réplicas casi no sube.** El cuello pasó a los dos nodos (4 vCPU compartidos con k6, PostgreSQL y el sistema). El autoscaler de nodos no agregó un tercero porque decide por los recursos **pedidos**, no por el uso real.
- **En k3d se repiten los patrones con valores 3 a 4 veces menores**, porque las réplicas, k6 y el resto del servicio comparten los núcleos de la notebook.

**El tamaño del lote importa más que todo lo anterior.** Con 3 réplicas y 5 clientes, en k3d la API procesó 37 dominios por segundo de a uno y **4.308 con lotes de 500**; en GKE, con lotes de 500, **8.433**. Casi todo el costo de un pedido es fijo: el modelo tarda ~0,004 ms por dominio. Por eso el consumidor manda lotes de 500, y por eso para clientes interactivos la capacidad se gana con réplicas.

## El flujo completo

Con lotes de 500, la capacidad de la API supera entre 20 y 80 veces lo que llega después de los filtros (~100 a 200 dominios por segundo). En GKE (8.433 por segundo) alcanzaría incluso para el stream crudo completo (~4.900 por segundo), sin filtrar. El componente que fijaba el límite era el consumidor, y después de la optimización le queda margen.

# Costos

| Concepto | Costo |
|---|---|
| Recursos permanentes (red, bucket, repositorio de imágenes, identidades, presupuesto) | prácticamente nulo |
| Plano de control del cluster zonal | cubierto por el crédito gratuito de GKE |
| Un nodo `e2-standard-2` | ~USD 0,07 por hora |
| Cada sesión en GKE (prueba, carga o capturas, de 35 a 60 minutos) | ~USD 0,05 a 0,15 |
| Desarrollo, observabilidad, reentrenamiento y la mayoría de las pruebas | sin costo (k3d en la notebook) |

**Estimación por dominio**, como orden de magnitud: dos nodos (~USD 0,13 por hora) procesaron ~8.400 dominios por segundo con lotes de 500, unos 30 millones por hora. Es **menos de un centavo de dólar por millón de dominios** en cómputo.

La disciplina de costos fue parte del diseño: el cluster se prende solo para trabajar, cada sesión termina con un apagado que verifica que no quedan clusters ni discos, el repositorio de imágenes se limpia solo y una alerta de presupuesto avisa antes de cualquier sorpresa.

# Limitaciones, ética y trabajo futuro

## Limitaciones técnicas

| Limitación | Trabajo futuro |
|---|---|
| **La deriva frente a Certificate Transparency no se corrigió**: el modelo marca ~40% de los dominios nuevos | negativos confiables: dominios de CT que siguen activos a los 30 días, nunca aparecieron en un feed y entraron a un ranking |
| Techo de recall de ~65% con solo el nombre | sumar señales de primera capa: DNS (ya se recolecta), antigüedad del dominio para una muestra |
| La base es una sola réplica, sin backups automáticos ni retención | réplica, `pg_dump` periódico a Cloud Storage y retención por fecha |
| Límite de tasa por réplica, no global | Ingress o almacén compartido |
| La API no está expuesta a internet | Ingress con TLS y límite global |
| Activar un modelo es un comando, no un commit | flujo declarativo: la versión en los valores y el cambio por Pull Request |
| Notificaciones de alertas desactivadas | activar Alertmanager con un receptor |
| Una sola zona | cluster regional, a mayor costo |
| Los feeds cubren una fracción mínima del phishing real | sumar fuentes y medir su cobertura |

## Implicancias éticas

**Datos.** Todas las fuentes son públicas y se usan según su licencia: PhiUSIIL (CC BY 4.0), Tranco, Cisco Umbrella, OpenPhish y Phishing.Database. El servicio guarda el hostname normalizado y **nunca la URL completa**, que puede llevar datos personales en la ruta o en los parámetros. Aun así, un hostname puede identificar a una persona (un sitio personal), y la base todavía no tiene una política de retención: en producción habría que fijar cuánto tiempo se guarda cada verificación y quién puede consultarla. Los reportes muestran las URLs maliciosas desactivadas (`hxxp`, `[.]`), para que nadie las abra por error.

**Sesgos.** Los errores no caen al azar. Los falsos positivos recaen sobre sitios chicos, nuevos, con subdominios o alojados en plataformas gratuitas: los de emprendedores, estudiantes y organizaciones pequeñas, mientras que los sitios grandes quedan siempre limpios. Frente a la población de Certificate Transparency, el modelo marca cerca del 40% de los dominios nuevos. Por eso las métricas se reportan junto con casos de control y pruebas sobre otra población: una precisión alta en el dataset no garantiza un comportamiento justo en el mundo real.

**Uso.** Es una primera capa: su salida es una señal para priorizar la revisión, no una sentencia. No debería usarse sola para bloquear, denunciar o dar de baja un sitio; esa decisión requiere el análisis del contenido (la segunda capa) o una persona. Por eso la API devuelve el score y no solo el veredicto, para que cada cliente elija el umbral según cuánto le cuesta cada error, y cada respuesta lleva la versión del modelo, para poder auditar y corregir una decisión. Del otro lado, un atacante podría usar la API para probar nombres hasta encontrar uno que no se marque: las API keys por cliente y el límite de tasa lo dificultan, y por eso la API no se expone abierta a internet.

# Conclusiones

El trabajo cumplió el objetivo de construir una primera capa de detección **completa y operable**: del dataset al modelo, del modelo a un servicio con contrato, del servicio a una plataforma reproducible en local y en la nube, con despliegue sin llaves, observabilidad, reentrenamiento controlado y pruebas de carga.

Tres aprendizajes atraviesan el trabajo:

1. **Las métricas del test no alcanzan.** El dataset traía atajos que daban un 99,5% de accuracy sin aprender nada; corregidos, el modelo rindió bien en el test, y aun así marcó el 40% de los dominios reales. Cada etapa tuvo que medir el sistema **donde va a funcionar**.
2. **La infraestructura es lo que permite medir y corregir.** El hallazgo de la deriva salió del flujo real; el del consumidor saturado, de la observabilidad; y la decisión de no promover un modelo peor, de una evaluación con datos independientes en el tiempo. Sin esa infraestructura, cada uno habría sido un problema en producción.
3. **Operar con costo controlado es una decisión de diseño.** Infraestructura efímera, identidades con lo mínimo, límites explícitos y una alerta de presupuesto permitieron usar la nube cada vez que hizo falta, por centavos.

La primera capa ya anticipa a un feed público por horas en los casos medidos. Para que su salida sea usable sobre todo el flujo de dominios nuevos, el próximo paso es conseguir negativos confiables y sumar señales que el nombre solo no tiene.

# Referencias

- Prasad, A. y Chandra, S. (2024). *PhiUSIIL: A diverse security profile empowered phishing URL detection framework based on similarity index and incremental learning*. Computers & Security, 136. https://doi.org/10.1016/j.cose.2023.103545. Dataset en UCI Machine Learning Repository, licencia CC BY 4.0.
- Le Pochat, V. et al. (2019). *Tranco: A Research-Oriented Top Sites Ranking Hardened Against Manipulation*. NDSS Symposium.
- Cisco Umbrella Popularity List. https://umbrella-static.s3-us-west-1.amazonaws.com/index.html
- OpenPhish, feed comunitario. https://openphish.com
- Phishing.Database. https://github.com/Phishing-Database/Phishing.Database
- certstream-server-go (licencia MIT). https://github.com/d-Rickyy-b/certstream-server-go
- Template de la cátedra: dpetrocelli/infra-cloud-template. https://github.com/dpetrocelli/infra-cloud-template

# Anexo: capturas

![Pull Requests por etapa, todos integrados con merge commit](img/12-github-prs.png)

![Dashboard en Grafana: el flujo de Certificate Transparency](img/12-grafana-stream.png)

![CPU por proceso: el consumidor, después de la optimización](img/12-grafana-cpu.png)

![Alertas del caso en Prometheus](img/12-prometheus-alerts.png)

![Targets de Prometheus: los PodMonitors del servicio](img/12-prometheus-targets.png)

![Imágenes en Artifact Registry, etiquetadas con el SHA del commit](img/12-gcp-artifact-registry.png)

![Política de limpieza del repositorio de imágenes](img/12-gcp-cleanup-policy.png)

![Registro de modelos en Cloud Storage](img/12-gcp-bucket.png)

![Una versión del registro: el modelo y su metadata](img/12-gcp-bucket-version.png)

![Cuentas de servicio conectadas a la federación de identidades](img/12-gcp-wif-accounts.png)

![Presupuesto y alertas de facturación](img/12-gcp-budget.png)

![Nodos del cluster de GKE](img/12-gke-nodes.png)

![El servicio en GKE: nodos, pods, HPA, CronJob y descarga del modelo sin llaves](img/12-gke-kubectl.png)
