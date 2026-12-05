# Etapa 4 — Base de datos

PostgreSQL guarda cada verificación, las versiones del modelo, los entrenamientos y las etiquetas que llegan después. El código está en `phishing/db/` (`schema.sql`, `migrate.py`, `storage.py`), la base local en `compose/docker-compose.phishing.yml` y el despliegue en el chart `helm/charts/phishing-postgres/`.

## 1. Para qué se guarda

- **Auditoría.** Ante una falsa alarma se puede ver qué versión del modelo la generó, con qué score y con qué umbral.
- **Reentrenamiento (etapa 10).** Los dominios que el servicio vio, y que después un feed de phishing confirma, son datos **no vistos** para evaluar un modelo nuevo antes de promoverlo.
- **Anticipación** (pedida en la devolución). Cruzando cuándo marcamos un dominio con cuándo lo publicó un feed (OpenPhish, etc.), se mide cuánto antes lo detectamos.

## 2. Tablas

| Tabla | Contenido | Reglas que impone la base |
|---|---|---|
| `model_versions` | cada versión del registro: algoritmo, dataset (archivo y hash), métricas de test, controles, estado (`candidate`, `active` o `retired`) y fecha de promoción | nombre con formato `vAAAAMMDD_HHMMSS` (rechaza `latest`); **a lo sumo una versión activa** (índice único parcial) |
| `training_runs` | cada entrenamiento, **también los no promovidos**, con parámetros, resultado y motivo | estado dentro de `running`, `promoted`, `rejected` o `failed` |
| `predictions` | cada dominio verificado: fecha, origen (`api` o `stream`), cliente, versión, hostname, score, umbral y veredicto | score y umbral entre 0 y 1; índices por hostname y por fecha |
| `late_labels` | etiquetas tardías: dominio, si es phishing, fuente y fecha en que la fuente lo publicó | no se repite el mismo dominio para la misma fuente |
| vista `anticipation` | para cada dominio marcado como phishing que después publicó un feed, la diferencia entre ambas fechas | — |

Que las reglas estén en la base, y no solo en el código, hace que un error de programación no pueda dejar datos inválidos.

Decisiones:

- **Privacidad: se guarda el hostname normalizado, nunca la URL que mandó el cliente.** Rutas y parámetros pueden traer datos personales o tokens (`/reset?token=...`). Hay un test que lo verifica.
- **`predictions` no tiene clave foránea a `model_versions`, a propósito** con el objetivo que Guardar una predicción nunca falle porque falte la fila de una versión.
- **Las versiones de la base reflejan el registro.** `python -m db.storage register-all` copia las versiones del registro, y `activate` marca la que sirve la API, la misma `MODEL_VERSION`. El registro sigue siendo la fuente de los modelos; la base lleva su historia.

## 3. La base no puede tirar el servicio

La base sirve para auditar y reentrenar, no para contestar. Por eso:

- **La API escribe después de responder** (tarea en segundo plano). El cliente no espera a la base.
- **Si la escritura falla, la API sigue respondiendo.** El lote se pierde, se cuenta en `phishing_db_writes_total{result="error"}` y queda en el log. Se probó frenando PostgreSQL con la API corriendo: respondió normalmente y contó el error. Al volver la base, el pool reconectó solo.
- **`/healthz` no consulta la base.** Si lo hiciera, una caída de PostgreSQL sacaría a todas las réplicas del balanceador.
- **Timeouts cortos:** 2 s para conectar y 5 s por consulta, para que una base lenta no deje colgados los hilos de la API.
- **La API arranca aunque la base esté caída:** el pool de conexiones sigue intentando conectarse en segundo plano.

Costo de esta decisión: si un pod queda fuera de servicio justo después de responder, ese lote no queda guardado. Se acepta porque la alternativa, esperar a la base antes de responder, haría que su latencia y su disponibilidad fueran las del servicio.

## 4. Esquema y migración

- `db/schema.sql` es **idempotente** (`CREATE ... IF NOT EXISTS`, `CREATE OR REPLACE VIEW`): aplicarlo de nuevo no cambia nada, así que puede correr en cada despliegue.
- Lo aplica `python -m db.migrate`, en una transacción y con un **advisory lock**: si dos migraciones arrancan a la vez, la segunda espera.
- **No lo corre la API al arrancar.** Con varias réplicas arrancando juntas competirían. En el cluster va a ser un Job de Kubernetes.

## 5. Despliegue: StatefulSet con volumen persistente

Chart `helm/charts/phishing-postgres/`, con el mismo patrón que el chart `anvil` del template original (lo sacamos en la etapa 8 junto con el resto del aula de blockchain):

- **StatefulSet + PVC:** el disco sobrevive al pod. Un reinicio o un cambio de nodo vuelve a montar los mismos datos.
- **Una réplica.** Varias requieren replicación primario/réplica. El que escala es la API.
- **Contraseña en un Secret creado aparte** (`kubectl create secret ...`), nunca en git ni en los values. Sin Secret, el chart no renderiza.
- **Sondas con `pg_isready`.** Readiness para no recibir conexiones antes de tiempo; liveness con margen de arranque.
- **Cierre limpio:** 60 s de gracia para que PostgreSQL escriba todo a disco al frenarse.
- **Service headless, solo interno:** la base no se expone fuera del cluster.
- **Misma versión en todos lados:** `postgres:18.7-alpine` en Compose, en el CI y en el chart.

Se validó con `helm lint` y `helm template`.

## 6. Pruebas

- Los tests de base usan un **PostgreSQL real** y un esquema nuevo por test, que se borra al terminar. No se tocan los datos reales.
- Sin `TEST_DATABASE_URL`, se saltean. En el **CI corren siempre**: GitHub Actions levanta `postgres:18.7-alpine` como contenedor de servicio (123 tests).
- Los tests de la API ignoran la `DATABASE_URL` de la terminal, para no escribir datos de prueba en la base real.

## 7. Limitaciones

- **Sin alta disponibilidad.** Una sola réplica: si el pod o su nodo caen, la base no está hasta que Kubernetes la reprograma. El servicio sigue respondiendo, pero se pierden los registros de ese lapso.
- **Sin backups automáticos.** Queda como mejora un CronJob con `pg_dump` hacia Cloud Storage. En GKE, el disco persistente además admite snapshots.
- **Crecimiento de `predictions`.** Estimación: unos 200 bytes por fila contando los índices. Con 1 millón de verificaciones por día son ~200 MB diarios, así que el disco de 2 GiB alcanza para unos 10 días. Hace falta una política de retención (borrar o archivar lo viejo, o particionar por fecha). El volumen real se mide con las pruebas de carga.
- **Escritura en segundo plano.** Se pierden los lotes de un pod que muqueda fuera de servicio justo después de responder.
