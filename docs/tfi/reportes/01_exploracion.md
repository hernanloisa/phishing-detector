# Etapa 1 — Exploración de PhiUSIIL y medición del sesgo

> Reporte generado por `phishing/analysis/report.py` a partir de `01_exploracion.json` y `01_sesgo.json`. No editar a mano: se regenera.

Archivo de origen: `PhiUSIIL_Phishing_URL_Dataset.csv` · Filas: 235.795 · Exploración: 2026-11-26T14:26:28+00:00 · Sesgo: 2026-11-27T11:53:35+00:00

## 1. Composición por clase

| | Legítimas | Phishing |
|---|---:|---:|
| Filas | 134.850 | 100.945 |
| Hostnames únicos | 134.850 | 84.302 |
| Dominios registrables únicos | 132.186 | 65.628 |
| Largo de URL (mediana) | 27 | 34 |
| Largo de URL (percentil 95) | 36 | 99 |
| % HTTPS | 100,00 % | 48,74 % |
| % empieza con www | 100,00 % | 41,40 % |
| % tiene path | 0,00 % | 27,20 % |
| % tiene query | 0,00 % | 6,02 % |
| % IP como host | 0,00 % | 0,60 % |
| **% exactamente https://www.dominio** | **100,00 %** | **1,03 %** |
| Subdominios (promedio) | 0,030 | 0,421 |
| URLs que no se pudieron normalizar | 0 | 0 |

![Formato por clase](figs/01_formato_por_clase.png)

## 2. Modelo atajo de formato

Regresión Logística que solo ve cómo está escrita la URL, sin ninguna información del dominio. División 80/20 estratificada, semilla 42.

- Features: `is_https, has_www, has_path, has_query, path_depth`
- Accuracy: **99,50 %** (referencia, responder siempre "legítima": 57,19 %)
- Precisión phishing: 100,00 % · Recall phishing: 98,84 % · F1: 99,41 %

| | Predijo legítima | Predijo phishing |
|---|---:|---:|
| **Era legítima** | 26.970 | 0 |
| **Era phishing** | 235 | 19.954 |

Invariancia sobre 26.970 sitios legítimos del test:

| El mismo sitio legítimo, escrito como… | % marcado como phishing |
|---|---:|
| `https://www.sitio (como en el dataset)` | 0,00 % |
| `https://sitio (sin www)` | 100,00 % |
| `http://sitio (http, sin www)` | 100,00 % |
| `https://www.sitio/ayuda/contacto` | 100,00 % |
| `https://www.sitio/buscar?q=...` | 100,00 % |

## 3. Modelo atajo de estructura

Regresión Logística que solo ve cuántos subdominios tiene el hostname normalizado. Misma división.

- Features: `n_subdomains`
- Accuracy: **69,84 %** (referencia, responder siempre "legítima": 57,19 %)
- Precisión phishing: 89,55 % · Recall phishing: 33,46 % · F1: 48,72 %

| | Predijo legítima | Predijo phishing |
|---|---:|---:|
| **Era legítima** | 26.182 | 788 |
| **Era phishing** | 13.433 | 6.756 |

Invariancia sobre 26.970 sitios legítimos del test:

| El mismo sitio legítimo, escrito como… | % marcado como phishing |
|---|---:|
| `sitio (como en el dataset)` | 2,92 % |
| `mail.sitio` | 99,99 % |
| `ayuda.sitio` | 99,99 % |
| `campus.sitio` | 99,99 % |

![Prueba de invariancia](figs/01_invariancia.png)

## 4. Verificación de la normalización

10.000 de 10.000 variantes de escritura de sitios legítimos (100,00 %) se normalizan al mismo hostname con `phishing/core/urls.py`.

## 5. Dominios

- Hostnames únicos: 219.094
- Filas con hostname repetido: 16.701
- Hostnames en ambas clases: 58
- Dominios registrables en ambas clases: 106
- Ejemplos: `1x[.]com`, `acm[.]org`, `adgf[.]am`, `adobe[.]com`, `agilecrm[.]com`, `airlinemeals[.]net`, `alphauniforms[.]ae`, `amna[.]gr`, `bestdoctors[.]com`, `bnpb[.]go[.]id`

## 6. Sufijos más frecuentes

| Legítimas | | Phishing | |
|---|---:|---|---:|
| `com` | 68.757 | `com` | 34.936 |
| `org` | 16.516 | `web.app` | 5.754 |
| `net` | 3.993 | `firebaseapp.com` | 5.594 |
| `co.uk` | 3.807 | `ru` | 2.951 |
| `de` | 3.307 | `repl.co` | 2.882 |
| `edu` | 1.856 | `net` | 2.788 |
| `it` | 1.577 | `top` | 2.326 |
| `com.au` | 1.574 | `io` | 2.163 |
| `nl` | 1.536 | `org` | 1.513 |
| `ca` | 1.356 | `xyz` | 1.448 |

## 7. Muestras (desactivadas: `hxxp` y `[.]`)

**Legítimas:** `hxxps://www[.]atelierozmoz[.]be` · `hxxps://www[.]diemon[.]com` · `hxxps://www[.]wausauschools[.]org` · `hxxps://www[.]paademode[.]com` · `hxxps://www[.]boxturtles[.]com` · `hxxps://www[.]mmstadium[.]com` · `hxxps://www[.]brswimwear[.]com` · `hxxps://www[.]leathercouncil[.]org`

**Phishing:** `hxxp://www[.]soeme[.]com` · `hxxp://www[.]v2cde1b0d66c767a23cfb34c14552836d3[.]ws` · `hxxps://locateme[.]co[.]nz/wp-content/jam/ichiemagiksouthwest123[.]html` · `hxxp://www[.]kwan078lj[.]web[.]app` · `hxxps://jumptruegallery[.]000webhostapp[.]com/download-documents` · `hxxps://www[.]jcb[.]dotcombinations[.]com/` · `hxxps://www[.]1000bottlesparty[.]com/jp` · `hxxp://www[.]artzvuk[.]by`
