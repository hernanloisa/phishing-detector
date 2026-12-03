# Etapa 5 — Flujo continuo de dominios nuevos

La primera capa procesa, además de los pedidos de los clientes, un **flujo continuo** de dominios nuevos tomado de Certificate Transparency. Código: `phishing/stream/` (`pipeline.py`, `consumer.py`, `enrich.py`) y `phishing/analysis/known_domains.py`.

## 1. Fuente: Certificate Transparency

Cada certificado TLS que emite una autoridad certificante se publica en logs públicos de CT. Un sitio de phishing casi siempre usa HTTPS, así que su certificado aparece en CT minutos después de crearse, muchas veces antes de que se use en una campaña.

Para leer los logs se usa [certstream-server-go](https://github.com/d-Rickyy-b/certstream-server-go) (licencia MIT), un proyecto de código abierto de terceros que se conecta a los logs de CT y publica los dominios de cada certificado nuevo por WebSocket. **El software no es nuestro, pero la instancia sí:** se usa su imagen publicada con versión fija (`0rickyy0/certstream-server-go:v1.10.1`) y se corre en nuestra infraestructura (Docker Compose en desarrollo, Kubernetes en el cluster), igual que PostgreSQL. La alternativa era conectarse al servicio público `certstream.calidog.io`, que opera un tercero en sus servidores. Se descartó porque tuvo caídas largas sin respuesta del mantenedor ([issue de dic. 2023 y feb. 2024](https://github.com/CaliDog/certstream-python/issues/60)) y porque depender de un servicio gratuito operado por otro sería un punto único de falla. Con la instancia propia, la versión queda fija, tenemos sus métricas y el ambiente se puede reproducir. El costo es un componente más que operar.

Recorrido de un dominio:

    Logs de CT (internet)
      -> certstream-server-go (propio)
      -> consumidor (filtros, cola, lotes)
      -> API /v1/check con source "stream"
      -> PostgreSQL (marcados + muestra del 1%)
      <- enriquecimiento DNS (proceso aparte, sobre lo marcado)

## 2. Volumen medido

Medición real de 2 minutos (2/12/2026):

| | por segundo |
|---|---|
| Dominios crudos | 5.187 |
| Comodines (`*.`) | 24% del total |
| Hostnames únicos en la ventana | 1.665 |
| Dominios registrables únicos | 918 |

Cada hostname llegó en promedio **3,1 veces**: el mismo certificado se publica en 2 o 3 logs, como precertificado y como certificado final. Los más repetidos son infraestructura de nube (Cloudflare R2, Azure, AWS).

## 3. El consumidor

- **Lector:** lee el WebSocket, limpia (`*.`, `www.`), valida con la misma regla que la API y **nunca espera**. Si se corta, reconecta con espera creciente (1 a 30 s).
- **Filtros** (sección 4): saltea dominios registrables conocidos y evalúa **una vez por dominio registrable** dentro de la ventana.
- **Cola acotada (50.000)** y **workers (4)** que mandan lotes de hasta 500 dominios, o lo que haya en 1 s, a la API, con su propia key (`certstream`). El flujo es un cliente más del servicio compartido: su carga es la que hace escalar a la API.
- **Ante fallas:** con 429 espera `Retry-After`; con 5xx o sin conexión reintenta con espera creciente, hasta 5 veces; con un 4xx descarta. **La memoria es acotada a propósito**: en una caída larga se pierden dominios, y se cuentan en `stream_domains_dropped_total{reason}`. El contrato de la API se corrigió en ese sentido.
- **Métricas** (`:9101/metrics`): recibidos, salteados por motivo, verificados por resultado, perdidos por motivo, largo de cola, llamadas a la API y su latencia, reconexiones, y la hora del último mensaje de CT (base para la alerta del caso, etapa 9).

## 4. El hallazgo: el modelo no generaliza a la población de CT

**Primera corrida, solo con deduplicación por hostname** (336.188 dominios recibidos, 126.976 verificados): el modelo marcó como phishing el **58%**.

| Score | Dominios | % de lo verificado |
|---|---|---|
| 0,99 o más | 38.872 | 31% |
| 0,95 a 0,99 | 32.815 | 26% |
| 0,50 a 0,95 | 47.760 | — |

Los registrables más marcados eran `aws.dev` (9.443), `chatgpt.site` (6.413), `dyingbirds.com` (5.070), `cloudflarestorage.com`, `sfdc.net`, `azure.com`, `snowflake.com` y `sslip.io`: infraestructura de grandes empresas con nombres de máquina (hashes y dígitos) y plataformas de desarrollo.

**Subir el umbral no alcanza:** aun con 0,99, un tercio de CT saldría marcado. El modelo está muy seguro de cosas que no son phishing.

**Causa: cambio de distribución.** El modelo aprendió de PhiUSIIL, donde los legítimos son sitios populares y los nombres con dígitos o con TLD poco común son casi siempre phishing. Son justamente las dos señales que la ablación (etapa 2) mostró como dominantes. En CT esas características son normales: máquinas, servicios y sitios chicos. Las métricas del test (F1 0,75) **no describen el comportamiento en producción**.

**Segunda corrida, con los filtros de la sección 3** (741.333 recibidos):

| | dominios | % de lo recibido |
|---|---|---|
| Salteados: registrable conocido (Umbrella) | 225.112 | 30,4% |
| Salteados: registrable ya visto en la ventana | 381.172 | 51,4% |
| Verificados | 134.784 | 18,2% |
| Marcados como phishing | 54.313 | 7,3% (40% de lo verificado) |

Los filtros bajan la carga a la API a menos de un quinto, de unos 5.200 a unos 950 dominios por segundo. Pero el modelo sigue marcando el 40% de los dominios nuevos, unos 380 por segundo, **una tasa que ningún analista o sistema puede usar**. La solución no es el umbral ni otro filtro, sino **reentrenar con la población real**: es el argumento central del ciclo de reentrenamiento (etapa 10).

## 5. Qué se guarda del flujo

Guardar todo serían decenas de GB por día. Del flujo se guardan:

- **todos los dominios marcados**, que son los que importan para medir la anticipación;
- **una muestra al azar del 1% de los no marcados** (`STREAM_SAMPLE_RATE`), con su score. Es la muestra representativa de CT para evaluar y reentrenar. Cada fila de la muestra representa a 100 dominios.

## 6. Enriquecimiento DNS, solo para lo marcado

`stream/enrich.py` es un proceso aparte, para no sumar latencia a la API, que consulta para cada dominio marcado:
- `resolves`: si el hostname tiene registro A o AAAA;
- `has_mx`: si el registrable tiene servidor de correo.

Va **de lo más nuevo a lo más viejo** y a velocidad acotada (20 por segundo por defecto), porque los servidores DNS limitan.

En una prueba real con 274 dominios marcados, el 66% resolvía y el 26% tenía MX. Con unos 380 marcados por segundo y 20 consultas por segundo, se enriquece una fracción. Los datos son features candidatas para el reentrenamiento.

## 7. Fuera del alcance

- **Antigüedad del dominio (RDAP/WHOIS):** los registros permiten pocas consultas por minuto, lejos de este volumen. Se podría aplicar a una muestra chica de lo marcado.
- **Lista diaria de dominios recién registrados:** las fuentes son pagas o tienen condiciones de uso restrictivas. CT ya cumple la función de detectar dominios nuevos, con minutos de demora en lugar de un día.

## 8. Limitaciones

- **Ventana de deduplicación de minutos** (500.000 registrables en memoria): un dominio que reaparece horas después se vuelve a evaluar. Una ventana de días requiere un almacén compartido (Redis o un filtro de Bloom).
- **La lista de conocidos es fija** (Umbrella del 25/11/2026). Hay que regenerarla periódicamente.
- **Un dominio conocido que fue comprometido no se evalúa**, y de un dominio nuevo se evalúa **solo el primer subdominio** que aparece en la ventana.
- **Si se reinicia certstream-server-go**, se pierden los certificados de esos segundos.
- **La anticipación todavía no se midió:** hacen falta las etiquetas tardías de un feed de phishing, que se cargan en la etapa 10.
- **El modelo actual no sirve para alertar sobre el flujo** (sección 4) hasta reentrenarlo con la población de CT.
