# Etapa 1 — Datos y sesgo: decisiones

Este documento explica qué se decidió sobre los datos y por qué. Los números salen del reporte [reportes/01_exploracion.md](reportes/01_exploracion.md), que se regenera con `phishing/analysis/report.py`.

## 1. Origen de datos

**PhiUSIIL Phishing URL Dataset** (Prasad y Chandra, 2024), publicado en el UCI Machine Learning Repository con licencia CC BY 4.0.

- Se obtiene con la librería oficial de UCI, `ucimlrepo` (id 967), mediante `phishing/analysis/download_dataset.py`.
- 235.795 URLs: 134.850 legítimas y 100.945 de phishing. Última actualización del dataset: 12/05/2024.
- Etiquetas originales: `1` = legítima, `0` = phishing. En el código se invierten (`is_phishing = 1 - label`) para que la clase a detectar sea la positiva.
- La descarga guarda un hash SHA-256 del archivo en `data/raw/metadata.json`. Cada versión del modelo va a registrar ese hash, para demostrar que todas se entrenaron con el mismo archivo.
- El dataset no se versiona en git: en la nube vive en Cloud Storage.

## 2. El problema indicado en la devolución

> "En PhiUSIIL todas las URLs legítimas están escritas como `https://www.dominio`, sin path. Si se entrena de esta forma, el modelo aprende el formato y no el phishing."

**CONFIRMADO y MEDIDO:**

| | Legítimas | Phishing |
|---|---:|---:|
| Escritas exactamente como `https://www.dominio` | 100 % | 1,03 % |
| Tienen path | 0 % | 27,20 % |

Para cuantificarlo se entreno un **modelo atajo**: una Regresión Logística que solo ve cómo está escrita la URL (https, www, path, query) y nada del dominio.

- Accuracy: **99,50 %**. Como referencia, responder siempre "legítima" sin mirar nada ya acierta el 57,19 %, porque esa es la proporción de legítimas en el dataset.
- Precisión de phishing: 100 %. Recall: 98,84 %.

Un modelo que no sabe nada del sitio acierta casi todo. La **prueba de invariancia** muestra el costo: al reescribir sitios legítimos del test sin `www`, con `http` o con una página interna, el modelo atajo marca el **100 %** como phishing.

## 3. Decisión: la unidad de análisis es el hostname normalizado

Toda entrada (URL completa o dominio suelto) se reduce a su **hostname sin `www`**: se descartan el esquema, el puerto, el path, la query y el fragmento. Se implementa en `phishing/core/urls.py`, y la usan el entrenamiento, la API y los workers.

**Por qué:**
- **Elimina el atajo de formato por construcción.** El modelo nunca ve si la URL tenía `https`, `www` o path.
- **Coincide con las fuentes de la primera capa.** Los certificados nuevos (Certificate Transparency) y las listas de dominios recién registrados traen dominios, no URLs con path. Con esta decisión, el modelo recibe lo mismo desde cualquier entrada.
- **Es rápido y barato.** No hace falta visitar la página: la segunda capa (análisis de contenido) queda fuera del alcance, como se acordó.

**Qué se pierde:** las señales del path, como `/wp-admin/login.php` o `/verify-account`, que en un phishing real son informativas. Es una limitación consciente, que se retoma en la reflexión crítica.

**Detalles de la implementación:**
- El dominio registrable se calcula con la *Public Suffix List*, incluida su sección privada. Así, `x.web.app` o `x.github.io` cuentan como dominios propios y no como `web.app` o `github.io`.
- La lista se usa desde la copia incluida en la librería `tldextract`, sin descargarla: el resultado es reproducible y no depende de la red.
- Los dominios con caracteres internacionales se convierten a punycode (`xn--...`).

## 4. Verificación

- **Tests automáticos** (`phishing/tests/test_urls.py`): la misma URL legítima escrita de 9 formas distintas produce siempre el mismo resultado.
- **Sobre el dataset real**: 10.000 de 10.000 variantes de escritura de sitios legítimos se normalizan al mismo hostname.

Con esto el atajo de formato queda **ELIMINADO**.

## 5. Sesgos encontrados en la exploración

La normalización resuelve el sesgo de **escritura**, pero la exploración mostró otros dos que tienen un origen distinto: **cómo se eligieron las URLs legítimas**. Salieron de un ranking de sitios populares (Open PageRank), que lista dominios principales.

### 5.1 Subdominios

| | Legítimas | Phishing |
|---|---:|---:|
| Subdominios en promedio | 0,03 | 0,42 |

Un modelo atajo que solo ve cuántos subdominios tiene el hostname llega a 69,84 % de accuracy, pero con **89,55 % de precisión**: cuando dice "phishing" porque hay un subdominio, acierta 9 de cada 10 veces. Es una señal que cualquier modelo real va a aprender.

La invariancia muestra el riesgo: un sitio legítimo con `mail.`, `ayuda.` o `campus.` adelante se marca como phishing en el **99,99 %** de los casos. En producción, eso significa bloquear `mail.google.com` o `campus.universidad.edu.ar`.

### 5.2 Plataformas de hosting gratuito

| Sufijos frecuentes en phishing | URLs | En legítimas |
|---|---:|---:|
| `web.app` (Firebase) | 5.754 | ninguna en el top 10 |
| `firebaseapp.com` (Firebase) | 5.594 | ninguna en el top 10 |
| `repl.co` (Replit) | 2.882 | ninguna en el top 10 |

Los atacantes usan estas plataformas porque crear un sitio es gratis, rápido y viene con HTTPS. Pero también alojan muchísimas aplicaciones legítimas que no están en un ranking de sitios populares. Un modelo entrenado con este dataset aprendería "está en Firebase → phishing".

### 5.3 Corrección del sesgo de subdominios: Cisco Umbrella

**Fuente elegida:** la [Cisco Umbrella Popularity List](https://umbrella-static.s3-us-west-1.amazonaws.com/index.html), el millón de nombres más consultados en el DNS de Cisco. Este set de datos a diferencia de otros rankings, incluye subdominios. Se usa la lista del 25/11/2026 (archivo histórico, para que el dataset sea reproducible). La página no indica licencia: se usa con fines académicos y citando la fuente.

**Cuidado:** Umbrella mide tráfico DNS, no legitimidad. El 80 % de sus nombres tiene tres o más partes, y muchos son técnicos (CDN, APIs, publicidad). Por eso no se toma cualquier nombre.

**Selección** (`phishing/analysis/add_umbrella.py`):
- solo subdominios de dominios que ya son **legítimos en PhiUSIIL** (por ejemplo `mail.google.com`, porque `google.com` es legítimo): el dominio padre respalda la etiqueta;
- se excluye cualquier hostname o dominio con phishing;
- como máximo **5 por dominio**, los más populares según Umbrella, para que unos pocos sitios grandes (`webex.com` tenía 9.611 candidatos) no dominen;
- **sin filtrar por la forma del nombre** (largo, números): eso crearía un atajo nuevo, "subdominio simple → legítimo".

**Resultado:** se suman 14.770 legítimos de 5.661 dominios. El dataset combinado tiene 233.806 hostnames (36 % phishing).

| | Antes | Después |
|---|---:|---:|
| Legítimas con subdominio | 2,81 % | 12,41 % |
| Phishing con subdominio | 32,09 % | 32,09 % |
| Precisión del atajo de estructura | 87,71 % | 59,93 % |
| Ventaja del atajo sobre la referencia | +10,6 puntos | +3,9 puntos |

Tener subdominio pasó de ser casi una prueba de phishing (9 de cada 10) a una pista (6 de cada 10). La invariancia del atajo sigue cerca del 100 % porque un modelo de una sola variable funciona como un interruptor: mientras más de la mitad de los hostnames con subdominio sean phishing, los marca a todos. Esa prueba es demasiado gruesa para medir una mejora parcial; la precisión sí la muestra.

**Por qué no se sumaron más:** en el mundo real el phishing sí usa más subdominios, así que es una señal genuina. El objetivo no es anularla, sino que no decida sola. El control definitivo se aplica al **modelo real**: ninguna versión se promueve si marca como phishing la mayoría de los subdominios legítimos de control.

### 5.4 Sesgo de hosting gratuito: sin corrección por datos

Umbrella tiene solo 24 nombres en plataformas como `pages.dev`, `herokuapp.com` o `blogspot.com`, y todos son servidores técnicos, no aplicaciones. Este sesgo no se puede corregir con esa fuente. Se trata en el diseño de las features y queda como limitación documentada. Parte del sesgo es real: los atacantes usan mucho estas plataformas. El riesgo es que el modelo lo exagere y marque cualquier sitio alojado ahí.

## 6. Limpieza de datos

Se aplica en `phishing/core/dataset.py`, que también va a usar el servicio de entrenamiento. Los conteos exactos están en [reportes/01_dataset.json](reportes/01_dataset.json).

| Regla | Filas | Decisión |
|---|---:|---|
| URLs que no se pueden normalizar | 0 | Se descartan. |
| Filas que repiten un hostname con la misma etiqueta | 16.643 | Se deduplican: queda una fila por hostname. |
| Hostnames con las dos etiquetas (58 hostnames, 2 filas cada uno) | 116 | Se descartan: son contradictorios. |
| Hostnames de dominios registrables que tienen las dos etiquetas | 147 | Se conservan y se marcan. Son casos reales: sitios legítimos con páginas o subdominios usados para phishing (por ejemplo `adobe.com` o `acm.org`). La marca permite evaluarlos por separado. |

**Resultado:** 219.036 hostnames, de 197.650 dominios registrables distintos.

| | Antes | Después |
|---|---:|---:|
| Legítimas | 134.850 (57,2 %) | 134.792 (61,5 %) |
| Phishing | 100.945 (42,8 %) | 84.244 (38,5 %) |

El phishing pierde más filas porque muchas de sus URLs eran páginas distintas del mismo sitio. El desbalance resultante es moderado y no requiere rebalancear: alcanza con evaluar con precisión, recall y F1, además de accuracy.

En la etapa 2, la división train/test se hace **agrupando por dominio registrable**: todos los hostnames de un mismo dominio quedan del mismo lado. Así, el test mide lo que importa en producción: si el modelo reconoce dominios que nunca vio.

## 7. Implicancias éticas

- **A quién perjudica el error.** Con estos sesgos, los falsos positivos no caerían al azar: recaerían sobre sitios pequeños, nuevos, con subdominios o alojados en plataformas gratuitas. Son justamente los de emprendedores, estudiantes u organizaciones chicas, mientras que los sitios grandes quedan siempre "limpios".
- **Precisión aparente.** Un 99,5 % de accuracy sobre este dataset no dice nada sobre el comportamiento real. Por eso las métricas del modelo se van a reportar junto con las pruebas de invariancia.
- **Manejo de URLs maliciosas.** Los reportes muestran las URLs desactivadas (`hxxp`, `[.]`), para que nadie pueda abrirlas por error.

## 8. Archivos relacionados

| Archivo | Qué hace |
|---|---|
| `phishing/core/urls.py` | Normalización de URLs (compartida por todo el sistema) |
| `phishing/analysis/download_dataset.py` | Descarga con `ucimlrepo`, hash y metadata |
| `phishing/analysis/explore.py` | Estadísticas por clase y análisis de dominios |
| `phishing/analysis/bias_test.py` | Modelos atajo y pruebas de invariancia |
| `phishing/analysis/report.py` | Reporte legible y gráficos |
| `docs/tfi/reportes/01_exploracion.md` | Reporte con todos los números |
