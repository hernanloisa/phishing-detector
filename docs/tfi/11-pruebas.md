# Etapa 11 · Pruebas y análisis

## 1. El consumer: perfilado y optimización

**Problema (etapa 9).** Con el stream real, el consumer usaba un núcleo entero (0,99) y el p95 de sus lotes llegaba a ~10 s, con `ReadError` y reconexiones del WebSocket. La API, en cambio, estaba casi ociosa.

**Perfilado.** Se corrió el consumer real bajo `py-spy` durante 70 s, contra un certstream local y la API de k3d. El 40% de toda la CPU se iba en `accept()`, y casi todo eso en normalizar **cada** nombre recibido, incluso los que después se descartan:

| Dentro de `accept()` | Peso aproximado |
|---|---|
| `_hostname_from` (parsear como URL) | ~27% |
| `tldextract` (dominio registrable) | ~25% |
| `_is_ip`: `ipaddress.ip_address` lanzando y atrapando una excepción por cada nombre | ~21% |
| `check_hostname` | ~4% |

**Optimizaciones**, sin cambiar el comportamiento (los tests existentes pasan igual):

1. **Caché acotada** (`lru_cache`, 200.000 entradas, ~50 MB) de nombre limpio a (hostname, dominio registrable). Certificate Transparency repite muchísimo: el mismo certificado aparece en varios logs y las renovaciones repiten nombres.
2. **Atajo en `_is_ip`**: una IPv4 solo tiene dígitos y puntos y una IPv6 siempre tiene `:`. Un nombre con letras y sin `:` no es una IP, sin llamar a `ipaddress`. Como `_is_ip` es de `core/`, también lo aprovechan la API y el entrenamiento.

**Resultados.** Benchmark de `accept()` sobre 300.000 hostnames reales del stream:

| | Antes | Después |
|---|---|---|
| 1 pasada | 7.833 nombres/s | 10.551 nombres/s (+35%) |
| 2 pasadas | 8.328 nombres/s | 10.875 nombres/s (+31%) |

El benchmark subestima la caché: recorre 300.000 nombres distintos en orden con una caché de 200.000, el peor caso para una caché LRU. En el stream real las repeticiones llegan juntas en el tiempo. Medido en k3d con el stream real:

| Métrica | Antes (etapa 9) | Después |
|---|---|---|
| CPU del consumer | 0,99 núcleos (saturado) | **0,59 núcleos (-41%)** |
| Dominios recibidos por segundo | 4.000 a 6.000 | 4.885 |
| p95 de los lotes enviados a la API | ~10 s, con timeouts | **0,53 s** |
| Reconexiones del WebSocket en 10 min | frecuentes | 0 |

Se confirma el diagnóstico de la etapa 9: el problema nunca fue la API. Con el núcleo libre, el bucle de eventos vuelve a atender a tiempo las respuestas y los *ping* del WebSocket.

## 2. La API bajo carga

**Método.** k6 corre como Job **dentro del cluster** (`loadtest/phishing-k6-job.yaml`), así el Service reparte los pedidos entre todas las réplicas (un port-forward los mandaría a un solo pod). `loadtest/run-api-matrix.sh` fija las réplicas con el HPA desactivado, corre 60 s por cada nivel de concurrencia y vuelve a activar el HPA al final. Cada pedido es un `POST /v1/check` con un lote de dominios reales del stream (`loadtest/domains.txt`). Durante las pruebas el stream estuvo pausado para que no compitiera por la API. En las 26 corridas no hubo **ningún error**.

### Pedidos por segundo (lotes de 10 dominios)

| Réplicas | Concurrencia 1 | 2 | 5 | 10 |
|---|---|---|---|---|
| k3d, 1 | 7,4 | 6,6 | 6,4 | 7,3 |
| k3d, 3 | 10,5 | 11,1 | 17,4 | 26,2 |
| k3d, 5 | 9,3 | 17,6 | 25,3 | 30,3 |
| **GKE, 1** | 26,5 | 25,5 | 24,8 | 23,7 |
| **GKE, 3** | 26,8 | 28,8 | 92,1 | 91,4 |
| **GKE, 5** | 54,4 | 79,0 | 91,6 | 94,3 |

### Latencia p95 en ms (lotes de 10 dominios)

| Réplicas | Concurrencia 1 | 2 | 5 | 10 |
|---|---|---|---|---|
| k3d, 1 | 307 | 605 | 1.477 | 2.364 |
| k3d, 3 | 175 | 318 | 554 | 757 |
| k3d, 5 | 230 | 237 | 463 | 720 |
| **GKE, 1** | 74 | 146 | 321 | 608 |
| **GKE, 3** | 64 | 119 | 144 | 259 |
| **GKE, 5** | 22 | 50 | 194 | 203 |

**Lectura.**

1. **Una réplica atiende de a un pedido por vez.** Con una sola, el throughput queda fijo (~7 pedidos/s en k3d, ~25 en GKE) haya 1 o 10 clientes, y la latencia crece en proporción. Cuadra con la ley de Little: en GKE, 10 pedidos en vuelo ÷ 23,7 por segundo = 0,42 s, y la mediana medida es 0,40 s. El cálculo bloquea el proceso mientras puntúa, así que dentro de un pod la concurrencia no ayuda: **escalan las réplicas**.
2. **En GKE, de 1 a 3 réplicas el throughput se multiplica por 3,9** (de 23,7 a 91,4 pedidos/s con 10 clientes) y el p95 baja de 608 a 259 ms. En k3d el salto existe pero es menor: todas las réplicas comparten los núcleos de la notebook, junto con k6.
3. **De 3 a 5 réplicas casi no sube** (de ~92 a ~94 pedidos/s). El cuello de botella dejó de estar en la API: los dos nodos `e2-standard-2` (4 vCPU en total) también corren k6, PostgreSQL, que guarda cada predicción, y los pods del sistema. El autoscaler de nodos no agregó un tercero porque decide por los recursos **pedidos** (`requests`), no por el uso real: los 5 pods de la API entraban en dos nodos. Para seguir escalando habría que subir los `requests` de la API o usar nodos más grandes.
4. **El autoscaler sí agregó un segundo nodo** (13:06, `loadtest/results/gke/nodes.txt`) al sumarse el Job de k6 a lo que ya corría en el único nodo inicial.

### Tamaño del lote

3 réplicas, 5 clientes:

| Lote | k3d: dominios/s (p95) | GKE: dominios/s (p95) |
|---|---|---|
| 1 | 37 (266 ms) | — |
| 10 | 175 (554 ms) | 921 (144 ms) |
| 100 | 1.943 (523 ms) | — |
| 500 | 4.308 (1.046 ms) | **8.433** (769 ms) |

Casi todo el costo de un pedido es fijo: el modelo solo tarda ~0,004 ms por dominio. **Con lotes de 500, la API procesa más de 100 veces más dominios por segundo que de a uno.** Eso justifica que el consumer mande lotes de 500, y explica que para clientes interactivos, que consultan de a un dominio, la capacidad se gane agregando réplicas.

## 3. El flujo completo

| Métrica | Valor | Fuente |
|---|---|---|
| Dominios recibidos de CT | ~4.900 por segundo | `stream_domains_received_total` (k3d) |
| Enviados a la API después de filtrar repetidos y conocidos | ~100 a 200 por segundo | `stream_domains_checked_total` (etapa 9) |
| Latencia de un lote de 500 (consumer → API) | p95 0,53 s | `stream_api_request_seconds` |
| CPU del consumer | 0,59 núcleos | cAdvisor |
| Capacidad de la API con lotes de 500 | 4.308 dominios/s en k3d, 8.433 en GKE (3 réplicas) | k6 |
| Anticipación respecto de OpenPhish | 9 de 9 dominios marcados antes; mediana de 15,5 horas | vista `anticipation` (etapa 10) |

Con lotes de 500, la capacidad de la API supera en más de 40 veces lo que llega después de los filtros, y alcanza para el stream crudo completo. El componente que fijó el límite fue el consumer, y después de la optimización le quedan ~40 puntos de margen de CPU.

## 4. Costos

| Concepto | Costo |
|---|---|
| Sesión de pruebas en GKE (~1 h, 1 a 2 nodos `e2-standard-2`) | ~USD 0,10 a 0,15 |
| Un nodo `e2-standard-2` prendido | ~USD 0,07 por hora (~USD 49 por mes) |
| Tarifa del cluster zonal | cubierta por el crédito gratuito de un cluster zonal |
| Imágenes (Artifact Registry) y registro de modelos (bucket) | dentro de lo gratuito, con la política de limpieza de la etapa 8 |

**Estimación por dominio** (orden de magnitud): con lotes de 500, dos nodos (~USD 0,13 por hora) procesaron ~8.400 dominios/s, o sea ~30 millones por hora. Eso da **menos de un centavo de dólar por millón de dominios** en cómputo. Fuera de las pruebas, todo lo demás corrió en k3d sin costo.

## 5. Tropiezos y límites

- **py-spy no daba abasto** con la máquina cargada ("behind in sampling"): las proporciones son aproximadas, pero coincidieron con la mejora medida después.
- **El benchmark de la caché** es su peor caso (ver la sección 1). La medición que vale es la del stream real.
- **k3d no sirve para medir escalado horizontal**: todas las réplicas comparten la misma máquina. Por eso se repitió la matriz en GKE.
- **En GKE se probó la imagen de `main`** (`cdc0d59`), sin la optimización del consumer: no cambia la matriz, que mide la API con el stream pausado.
