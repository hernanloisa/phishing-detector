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
| Costo | ~USD 0,10 por hora de cluster; fuera de las pruebas, todo corrió en local sin costo |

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
