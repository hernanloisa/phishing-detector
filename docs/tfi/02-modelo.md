# Etapa 2 — Features, modelo y evaluación

Decisiones de la etapa 2: qué ve el modelo, cómo se lo evalúa, qué modelo se eligió y por qué, y qué no puede hacer. Los números salen de los reportes generados por los scripts de `phishing/analysis/` y `phishing/training/`, todos ubicados en [reportes/](reportes/).

Dataset usado: `combined_ds20261130_205218.csv` — 238.872 hostnames, 35,25% phishing (detalle en la sección 2).

## 1. Qué ve el modelo: features léxicas del nombre

La primera capa analiza **solo el nombre del dominio**, sin abrir la página. A partir del hostname ya normalizado (etapa 1), `core/features.py` calcula 16 features:

| Grupo | Features |
|---|---|
| Longitudes | `name_length`, `domain_label_length`, `subdomain_length`, `n_subdomains` |
| Caracteres | `n_hyphens`, `n_digits`, `digit_ratio`, `max_digit_run`, `vowel_ratio`, `domain_label_entropy` |
| Vocabulario | `n_suspicious_words` (login, verify, secure, account, wallet, …) |
| Marcas | `brand_in_name`, `brand_not_registrable` |
| Formato | `is_ip`, `is_punycode` |
| Categórica | `tld` |

Decisiones:

- **Longitudes y dígitos se calculan sin el sufijo.** Así `banco.com.ar` y `banco.com` no difieren en longitud solo por el país.
- **El TLD es solo la última etiqueta del sufijo.** Con la Public Suffix List completa, `web.app` o `firebaseapp.com` serían "TLD", y el modelo aprendería que todo lo alojado en esas plataformas es phishing (sesgo de hosting compartido, ver `01-datos-y-sesgo.md` sección 5.4). Usando solo `app` o `com` se evita ese atajo. Los TLD con menos de 50 apariciones se agrupan como "poco frecuentes".
- **Regla de marca.** `brand_in_name` indica si el nombre contiene una marca de la lista . `brand_not_registrable` indica si la marca aparece **fuera de su propio dominio**: `galicia-seguridad.xyz` (combosquatting) sí, `onlinebanking.bancogalicia.com.ar` no. Para eso cada marca tiene sus dominios oficiales en `OFFICIAL_LABELS` (por ejemplo `bancogalicia` para galicia o `microsoftonline` para microsoft).

Límites conocidos de la regla de marca:

- **Falsos positivos por subcadena:** `pineapple.com` contiene "apple". El modelo combina esta señal con las demás, así que no decide solo por ella, pero suma sospecha.
- **Etiquetas oficiales genéricas:** para outlook se aceptan `live` y `office`, por lo que un `outlook-login.office.xyz` no activaría `brand_not_registrable`. Se aceptó porque el TLD y las palabras sospechosas siguen marcándolo.
- **La lista de marcas es fija.** Una marca nueva requiere cambiar el código y reentrenar.

## 2. Segunda corrección de datos con Umbrella

Con el primer agregado de Umbrella (etapa 1), Random Forest marcaba como phishing subdominios legítimos de marcas (4 de los 18 subdominios de control) y también `mercadolibre.com.ar`. El diagnóstico fue que el dataset tenía muy pocos ejemplos legítimos con nombre de marca, y casi todo nombre con marca era phishing.

Corrección (`analysis/add_umbrella.py`):

- Se tomaron **455 dominios de marca** presentes en Umbrella y se agregaron hasta 100 subdominios legítimos de cada uno: **+5.100 hostnames legítimos** (fuente `umbrella_brand`).
- Se quitaron **44 hostnames de phishing alojado en plataformas legítimas** (subdominios de Google Docs, Dropbox, Binance). Son URLs de phishing reales, pero su hostname es el de la plataforma: a nivel de nombre son indistinguibles del uso legítimo. Detectarlos requiere ver la ruta o el contenido, es decir la **segunda capa**, fuera del alcance. Dejarlos enseñaría al modelo que `docs.google.com` es phishing.
- Se conservaron 7 casos de **TLD-squatting** (por ejemplo `outlook.kz`): la etiqueta coincide con la marca, pero el dominio registrable no es el oficial.

Resultado: los legítimos con subdominio pasan del 12,41% al 15,3%, y el dataset queda en 238.872 hostnames.

## 3. Cómo se evalúa

- **Split agrupado por dominio registrable** (`core/split.py`): 80% entrenamiento y 20% test con `StratifiedGroupKFold`, semilla 42. Todos los hostnames de un mismo dominio registrable caen del mismo lado. Sin esto, el modelo vería `a.ejemplo.xyz` en entrenamiento y `b.ejemplo.xyz` en test, y la métrica premiaría la memoria y no la generalización.
- **Validación cruzada de 5 folds**, también agrupada, para elegir hiperparámetros (`training/tune.py`). El test solo se usa al final.
- **Métrica principal: F1 de la clase phishing.** También se informan recall, precision, ROC-AUC y la matriz de confusión. Accuracy sola tiene problemas con clases desbalanceadas.
- **36 casos de control fijos** (`core/control_cases.csv`): 18 subdominios legítimos reales (`mail.google.com`, `auth.afip.gob.ar`, `onlinebanking.bancogalicia.com.ar`, …), 8 dominios legítimos sin subdominio y 10 patrones de phishing inventados. Se excluyen del entrenamiento. **Condición obligatoria:** un modelo que marca como phishing el 50% o más de los subdominios legítimos no se acepta, aunque tenga mejor F1. Es la prueba directa de que no volvió el sesgo de estructura de la etapa 1.
- **Casos difíciles:** hostnames cuyo dominio registrable aparece en las dos clases. Se miden aparte.

## 4. Modelos y elección

Cada entrenamiento queda como una versión fija en el registro (`registry/vAAAAMMDD_HHMMSS/`), con una copia de su metadata en [reportes/versiones/](reportes/versiones/). La comparación completa está en [reportes/02_modelo.md](reportes/02_modelo.md).

**Ronda A** (dataset con el primer agregado de Umbrella): la regresión logística dio F1 0,7143 y pasó los 36 controles. Random Forest dio un F1 mayor (0,7277), pero falló los controles de subdominios legítimos. Ese resultado motivó la corrección de la sección 2: **un mejor F1 no alcanza si el modelo aprendió un atajo**.

**Ronda B** (dataset final), en el mismo test:

| Modelo | F1 | Recall | Precision | ROC-AUC | Tamaño | Controles |
|---|---|---|---|---|---|---|
| Regresión logística | 0,7353 | 0,6317 | 0,8795 | 0,8697 | 16,7 KB | 36/36 |
| Random Forest | 0,7485 | 0,6533 | 0,8760 | 0,8720 | 54 MB | 36/36 |
| **LightGBM** | **0,7545** | **0,6541** | **0,8913** | **0,8837** | **1 MB** | **36/36** |

Hiperparámetros elegidos por CV: Random Forest `n_estimators=100, max_depth=None, min_samples_leaf=5` (CV de 9 min); LightGBM `n_estimators=300, learning_rate=0.1, num_leaves=31` (CV de 4,3 min).

**Se elige LightGBM:**

- Es el mejor en todas las métricas de test.
- Pesa 1 MB contra 54 MB de Random Forest, lo que importa para la imagen del contenedor y el arranque de cada réplica.
- Entrena en 6,5 s, lo que hace barato el reentrenamiento periódico (etapa 10).
- Las métricas de train y test son similares, sin señales de sobreajuste.

Matriz de confusión en test (umbral 0,5): 1.344 falsas alarmas y 5.825 phishing no detectados.

Dependencia de sistema: LightGBM necesita la librería `libgomp1`, que hay que instalar en la imagen Docker (etapa 6).

## 5. Umbral de decisión

El análisis de umbrales ([reportes/figs/02_umbral.png](reportes/figs/02_umbral.png)) es **descriptivo**: está hecho sobre el test y no se usa para elegir el umbral, porque elegirlo ahí sería ajustar con los datos de evaluación.

- Con umbral 0,40 se obtiene el mejor F1 (0,7570): detecta 641 phishing más que con 0,50, a cambio de 957 falsas alarmas más.
- Con umbral 0,25 el recall sube al 77%, con 5.363 falsas alarmas.

Decisiones:

- **La API devuelve el score (probabilidad), no solo el veredicto.** Cada sistema cliente puede elegir su umbral según cuánto le cuesta una falsa alarma: un filtro de correo que pone en cuarentena tolera menos que una herramienta de análisis que solo prioriza.
- **El umbral por defecto se fija en la etapa 10**, con datos no vistos por el modelo. Hasta entonces queda en 0,5.

## 6. Qué aprendió el modelo: importancia y ablación

Según la importancia por ganancia ([reportes/figs/02_importancia.png](reportes/figs/02_importancia.png)), dos features concentran dos tercios del total: `tld` (33,8%) y `n_digits` (32,7%). Les siguen `name_length` (6,2%), `n_hyphens` (5,4%), `subdomain_length` (3,9%) y `brand_in_name` (3,8%).

La importancia puede engañar cuando dos features dicen lo mismo, porque se reparten el mérito. Para verificarlo se reentrenó el mismo modelo sacando esas señales (`analysis/ablation.py`, [reportes/02_ablacion.json](reportes/02_ablacion.json)):

| Variante | F1 | ΔF1 | Recall | Precision | ROC-AUC | Controles |
|---|---|---|---|---|---|---|
| Todas las features | 0,7545 | — | 0,6541 | 0,8913 | 0,8837 | 36/36 |
| Sin TLD | 0,6638 | −0,0907 | 0,5457 | 0,8474 | 0,8142 | 35/36 |
| Sin dígitos | 0,6683 | −0,0862 | 0,5401 | 0,8761 | 0,8643 | 36/36 |
| Sin TLD ni dígitos | 0,5469 | −0,2076 | 0,4148 | 0,8024 | 0,7811 | 35/36 |

Conclusiones:

- **Las dos señales aportan información distinta.** Sacar ambas cuesta más (−0,21) que la suma de sacarlas por separado (−0,18): cuando falta una, la otra compensa en parte.
- **Lo que se pierde es recall, no precision.** Sin esas señales el modelo no genera más falsas alarmas: deja de ver phishing que solo ellas delatan, como dominios en TLD baratos o nombres del tipo `secure-login2231`.
- **El modelo no depende de una sola variable.** Sin ninguna de las dos, las 11 features restantes mantienen un ROC-AUC de 0,78 y una precision del 80%. Aun así, con todas las features está el mejor resultado, así que se conservan.

Implicancia operativa: las dos señales más fuertes son **fáciles de cambiar para un atacante y varían con el tiempo**. Los TLD abusados rotan según los precios y promociones de los registradores, y evitar dígitos no cuesta nada. Esto justifica:

- el **reentrenamiento periódico** con promoción solo si el modelo nuevo mejora en datos no vistos (etapa 10);
- el **monitoreo de la distribución de TLD en el flujo** como señal de deriva (etapa 9).

## 7. Límites del modelo

- **Techo de recall de ~65%.** Los tres algoritmos quedan en recall 0,63–0,65 con la misma información. El límite no es el algoritmo sino la señal disponible: muchos dominios de phishing tienen nombres comunes (`tienda-ofertas.com`) que, sin ver la página, el certificado o la antigüedad del dominio, no se distinguen de un comercio real. Las señales de la primera capa que faltan, como la antigüedad del dominio, el DNS y la Certificate Transparency, se suman con el flujo de la etapa 5. El contenido de la página es la segunda capa, fuera del alcance de este trabajo 
- **Casos difíciles.** En los 24 hostnames de test cuyo dominio registrable aparece en ambas clases, el recall es del 13% en los tres modelos. Mismo dominio, distinto subdominio: el nombre no alcanza para separarlos.
- **Phishing alojado en plataformas.** Se excluyó del entrenamiento (sección 2) y el servicio no lo detecta por diseño.
- **TLD-squatting.** `outlook.kz` tiene la etiqueta de la marca pero no es el dominio oficial, y la regla de marca no lo ve porque compara solo la etiqueta. Corregirlo requiere una lista de dominios oficiales completos por marca. Queda como mejora futura.
- **Generalización temporal sin medir.** El split agrupado mide generalización a dominios nuevos, pero no a phishing de otro momento. Esto se mide en la etapa 10 con datos posteriores al entrenamiento.
