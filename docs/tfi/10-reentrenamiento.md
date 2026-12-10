# Etapa 10 · Reentrenamiento continuo

## Objetivo

El modelo en producción (`v20261130_211552`, LightGBM entrenado con PhiUSIIL + Umbrella) marca alrededor del 40% de los dominios nuevos que llegan por Certificate Transparency: una deriva de distribución medida en las etapas 5 y 9. Esta etapa arma el ciclo para reentrenar con datos nuevos sin poner en riesgo lo que ya funciona: etiquetas externas, un dataset trazable, una competencia justa entre el modelo actual y uno nuevo, promoción con reglas explícitas, despliegue y rollback.

## Etiquetas tardías desde feeds públicos

`phishing/labels/feeds.py` descarga dos fuentes públicas y gratuitas y guarda en `late_labels` cada hostname con la primera vez que lo vimos ahí:

| Fuente | Contenido |
|---|---|
| OpenPhish (feed comunitario) | URLs de phishing confirmadas; rota casi completo en un día |
| Phishing.Database (`phishing-domains-ACTIVE.txt`) | dominios de phishing activos, cientos de miles |

**Protección contra datos falsos.** Un feed roto o envenenado no tiene que llegar al entrenamiento:

- solo hostnames públicos válidos, con la misma validación que la API, y sin direcciones IP;
- **nunca** un dominio cuyo dominio registrable esté en el top 10.000 de Tranco: son plataformas masivas, y un feed que las lista está equivocado o abusado;
- un feed con menos de 50 hostnames válidos se considera roto y se saltea;
- una corrida que agregaría más de max(2.000, 50% de lo que ya tiene la fuente) se aborta para esa fuente: una avalancha repentina es más probablemente un incidente que una ola real;
- la primera carga tiene que ser explícita (`--baseline`) y queda marcada. Esos dominios se publicaron antes de que empezáramos a mirar, así que la vista `anticipation` los ignora; si no, mostraría ventajas que nunca tuvimos.

La salida termina con código 1 si alguna fuente se salteó o se abortó, así un Job fallido es visible.

**Carga inicial (10/12):**

| Fuente | Válidos | Inválidos | Frenados por Tranco | Cargados |
|---|---|---|---|---|
| OpenPhish | 289 | 0 | 10 | 279 |
| Phishing.Database | 387.665 | 5.471 | 19.020 | 368.645 |

Los 19.020 frenados son casi seguro sitios de phishing alojados en plataformas grandes (subdominios de servicios de blogs o de hosting). Se pierden como ejemplos a cambio de la garantía de no etiquetar nunca una plataforma masiva como phishing.

**Automatización.** Un CronJob del chart (`feeds-cronjob.yaml`) corre la ingesta cada 6 horas con la misma imagen y la misma base, sin credenciales nuevas. La alerta `PhishingFeedsStale` salta si pasan 13 horas sin una ingesta exitosa (dos corridas perdidas). A mano: `make phishing-feeds` (con `FEEDS_ARGS=--baseline` la primera vez). El primer día entraron 272 etiquetas frescas de OpenPhish.

## Anticipación

La vista `anticipation` cruza las etiquetas frescas con la primera vez que el stream marcó cada dominio:

| Etiquetas frescas que el stream ya había visto | Marcadas antes que el feed | Mediana de ventaja |
|---|---|---|
| 9 | 9 | 15,5 horas |

Salvedades: la muestra es chica, y `observed_at` es cuándo nuestro CronJob vio el dominio, no cuándo el feed lo publicó. Como la máquina se suspendió de noche, entre dos consultas exitosas pasaron unas 9 horas, así que la ventaja real está entre unas 6,5 y 15,5 horas. En un cluster que no se suspende, con consultas cada 6 horas, el margen baja.

Antes de la carga, de los dominios del stream que ya figuraban en algún feed, el modelo había marcado 41 de 41. Ese número no mide el recall: el stream guarda todos los marcados pero solo una muestra de los no marcados, así que las omisiones casi no se ven.

## Dataset con población de CT

`phishing/training/ct_dataset.py` agrega al dataset base positivos de los feeds y negativos del stream, balanceados (hasta 40.000 por clase), con un metadata que registra el corte temporal, los parámetros y los hashes de los archivos.

- **Sesgo de selección del stream.** La base guarda todos los dominios marcados y solo una muestra de los no marcados (1%, y 5% en k3d durante esta etapa para juntar negativos más rápido). Tomar solo la muestra escondería los dominios legítimos que el modelo actual marca por error. Por eso los negativos se toman de los dos grupos en una proporción configurable (`--flagged-share`).
- **Exclusiones conservadoras.** Queda afuera todo dominio del stream cuyo dominio registrable aparezca en algún feed, y todo lo visto hace menos de `--min-age-hours` (12 h en esta etapa), porque los feeds publican con demora.
- **Sin fuga hacia la evaluación.** Las etiquetas observadas después del corte no entran al entrenamiento: son el conjunto fresco con el que se evalúa. La primera versión del script las incluía; se corrigió antes de entrenar.

## Champion / challenger

`phishing/training/challenge.py` (`make phishing-challenge`) entrena un challenger con el **mismo algoritmo e hiperparámetros** que el modelo activo (LightGBM, 300 árboles, `learning_rate` 0,1, 31 hojas): solo cambian los datos. Después evalúa **los dos** sobre datos que ninguno vio:

| Segmento | Contenido |
|---|---|
| `base` | población original, solo hostnames que estaban en el test de los dos modelos (agregar filas mueve el split; sin este filtro el modelo actual se evaluaría sobre su propio entrenamiento) |
| `ct` | filas de CT del test del challenger: el modelo actual nunca vio CT |
| `fresh` | etiquetas publicadas por los feeds después del corte del dataset (solo recall) |

**Regla de promoción** (todas tienen que cumplirse): mejorar la precisión promedio (PR-AUC) en `ct` en al menos 0,01; no perder más de 2 puntos de recall en `base`; con al menos 20 etiquetas frescas, no perder más de 5 puntos de recall en `fresh`; pasar los casos de control. La decisión y su motivo quedan en `training_runs`, el reporte completo en `docs/tfi/reportes/challenge_<versión>.json`, y una promoción activa la versión en `model_versions`.

### Primera competencia: rechazada

Dataset con la mezcla real del stream (42% de negativos tomados de dominios que el modelo actual marcaba).

| Segmento | Filas | Actual: AP / recall / marcados | Challenger: AP / recall / marcados |
|---|---|---|---|
| `base` | 12.135 | 0,942 / 0,789 / 39% | 0,941 / 0,776 / 38% |
| `ct` | 15.896 | 0,717 / 0,721 / 57% | **0,864** / 0,704 / **44%** |
| `fresh` | 271 | — / **0,930** | — / **0,435** |

**Rechazado**: `fresh recall drop 0.4945 > 0.05`. En `ct` el challenger parecía mucho mejor, pero perdía la mitad del phishing nuevo. Los negativos tomados de dominios marcados y no publicados por ningún feed contenían mucho phishing sin reportar (los feeds cubren una fracción mínima: de cientos de miles de dominios marcados del stream, solo 41 aparecían en un feed), y el modelo aprendió a dejar de marcar ese estilo de dominio. El test de `ct` tiene el mismo sesgo y no lo detectó. **Solo el conjunto fresco, etiquetado por una fuente independiente y en el tiempo, mostró el problema.**

### Segunda competencia: promovida

Mismo procedimiento, con negativos tomados solo de dominios que el modelo actual no marcaba (`--flagged-share 0`).

| Segmento | Filas | Actual: AP / recall | Challenger: AP / recall |
|---|---|---|---|
| `base` | 12.207 | 0,942 / 0,779 | 0,940 / 0,781 |
| `ct` | 15.816 | 0,919 / 0,727 | **0,930** / **0,753** |
| `fresh` | 271 | — / 0,930 | — / **0,937** |

**Promovido**: `v20261210_182856`. La mejora en `ct` es modesta (+0,0104 de AP, apenas por encima del mínimo) y no pierde phishing nuevo.

## Despliegue y rollback

`make phishing-model-activate VERSION=v...` activa la versión en `model_versions` y redespliega con ella. Volver atrás es activar una versión anterior. En k3d se probó ida, vuelta e ida: cada cambio tardó unos dos minutos y `/healthz` respondió cada vez con la versión esperada. En GKE el registro es el bucket: antes de activar una versión hay que subir su carpeta a `gs://<proyecto>-phishing-registry/registry/`.

## Resultado en producción: la deriva no bajó

Porcentaje de dominios del stream marcados como phishing, 30 minutos con cada modelo (consulta sobre `phishing_checks_total` en Prometheus):

| Modelo | Marcados |
|---|---|
| `v20261130_211552` (anterior) | 39,8% |
| `v20261210_182856` (nuevo) | 40,8% |

La diferencia está dentro de la variación normal del stream. **El reentrenamiento seguro no corrige la deriva.** Para que el modelo marque menos dominios de CT hay que enseñarle cuáles son legítimos, y los únicos ejemplos disponibles ("ningún feed lo publicó") traen demasiado phishing sin reportar: la primera competencia muestra qué pasa al usarlos. Lo que la etapa deja es el ciclo completo y seguro, con una regla que ya evitó promover un modelo peor.

**Trabajo futuro: negativos confiables.** Por ejemplo, dominios de CT que siguen activos después de 30 días, nunca aparecieron en un feed y entraron a un ranking como Tranco. Requiere semanas de observación, fuera del plazo del TFI.

## Tropiezos

- **CronJob con la máquina suspendida.** En 15 horas corrió una sola vez de las tres esperadas: con WSL suspendido, el cluster también duerme y las corridas de ese rato se pierden. Es el caso que vigila `PhishingFeedsStale`; en GKE no pasa.
- **Conteo de inserciones.** Después de un `executemany`, `cur.rowcount` dio 0 dentro del cluster aunque se habían insertado 272 filas (en los tests daba bien). Ahora se cuentan las filas antes y después dentro de la misma transacción.
- **Entrenamiento lento por competencia de CPU.** Con el stream corriendo (carga de ~43), el entrenamiento llevaba 25 minutos sin terminar; el mismo modelo tarda alrededor de un minuto. LightGBM usa todos los hilos y se degrada mucho cuando la CPU está saturada. Se pausó el stream para entrenar.
- **Fuga del conjunto fresco** al dataset de entrenamiento, detectada y corregida antes de la primera competencia.

## Costos

Toda la etapa corrió en k3d: sin costo. El crecimiento de la base (unos 600 MB por día con la muestra al 5%) queda en el disco local.
