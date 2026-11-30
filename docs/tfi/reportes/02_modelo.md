# Etapa 2 — Comparación de versiones del modelo

> Generado por `phishing/analysis/model_report.py` a partir de `reportes/versiones/*.json`. No editar a mano: se regenera.

## 1. Todas las versiones

| Versión | Algoritmo | Dataset | F1 test | Recall test | Controles |
|---|---|---|---:|---:|---|
| `v20261130_181235` | Regresión Logística | `combined_ds20261128_003222.csv` | 71,43 % | 60,13 % | pasa |
| `v20261130_201608` | Random Forest | `combined_ds20261128_003222.csv` | 72,77 % | 62,13 % | pasa |
| `v20261130_205346` | Regresión Logística | `combined_ds20261130_205218.csv` | 73,53 % | 63,17 % | pasa |
| `v20261130_210247` | Random Forest | `combined_ds20261130_205218.csv` | 74,85 % | 65,33 % | pasa |
| `v20261130_211552` | LightGBM | `combined_ds20261130_205218.csv` | 75,45 % | 65,41 % | pasa |

Solo son comparables las versiones entrenadas sobre el mismo dataset (mismo hash, misma división de test).

## 2. Versiones sobre el dataset actual (`combined_ds20261130_205218.csv`)

| | Regresión Logística | Random Forest | LightGBM |
|---|---:|---:|---:|
| Versión | `v20261130_205346` | `v20261130_210247` | `v20261130_211552` |
| Accuracy | 83,97 % | 84,52 % | 84,99 % |
| Precisión | 87,95 % | 87,60 % | 89,13 % |
| Recall | 63,17 % | 65,33 % | 65,41 % |
| F1 | 73,53 % | 74,85 % | 75,45 % |
| ROC-AUC | 0,8697 | 0,8720 | 0,8837 |
| F1 en train | 71,21 % | 75,53 % | 75,35 % |
| Falsas alarmas (test) | 1.457 | 1.557 | 1.344 |
| Phishing escapados (test) | 6.203 | 5.838 | 5.825 |
| Controles correctos | 36/36 | 36/36 | 36/36 |
| Tamaño del modelo | 16,7 KB | 54.329,2 KB | 1.049,4 KB |
| Entrenamiento (s) | 3,1 | 28,8 | 6,5 |
| Predicción (ms por hostname) | 0,0011 | 0,0041 | 0,0041 |
| Hiperparámetros | `{'C': 1.0, 'max_iter': 1000}` | `{'n_estimators': 100, 'max_depth': None, 'min_samples_leaf': 5}` | `{'n_estimators': 300, 'learning_rate': 0.1, 'num_leaves': 31}` |

![Comparación de versiones](figs/02_versiones.png)

## 3. Validación cruzada (5 particiones agrupadas por dominio)

**Random Forest** (450 s):

| Hiperparámetros | F1 promedio | ± | Recall | Precisión |
|---|---:|---:|---:|---:|
| `{'max_depth': None, 'min_samples_leaf': 5, 'n_estimators': 100}` **(elegida)** | 72,28 % | 0,0111 | 62,00 % | 86,66 % |
| `{'max_depth': None, 'min_samples_leaf': 1, 'n_estimators': 100}` | 71,50 % | 0,0090 | 62,61 % | 83,36 % |
| `{'max_depth': 20, 'min_samples_leaf': 1, 'n_estimators': 100}` | 69,64 % | 0,0162 | 56,83 % | 89,95 % |
| `{'max_depth': 20, 'min_samples_leaf': 5, 'n_estimators': 100}` | 69,45 % | 0,0151 | 57,04 % | 88,80 % |

**LightGBM** (183 s):

| Hiperparámetros | F1 promedio | ± | Recall | Precisión |
|---|---:|---:|---:|---:|
| `{'learning_rate': 0.1, 'n_estimators': 300, 'num_leaves': 31}` **(elegida)** | 73,35 % | 0,0087 | 62,55 % | 88,68 % |
| `{'learning_rate': 0.05, 'n_estimators': 300, 'num_leaves': 31}` | 73,32 % | 0,0100 | 62,62 % | 88,46 % |
| `{'learning_rate': 0.05, 'n_estimators': 300, 'num_leaves': 127}` | 73,15 % | 0,0089 | 62,13 % | 88,95 % |
| `{'learning_rate': 0.1, 'n_estimators': 300, 'num_leaves': 127}` | 72,85 % | 0,0101 | 61,88 % | 88,57 % |

## 4. Umbral de decisión (LightGBM, `v20261130_211552`)

Descriptivo: calculado sobre el test. Elegir el umbral de producción con esta tabla sería ajustar con datos de test; esa elección queda para la etapa de reentrenamiento.

| Umbral | Precisión | Recall | F1 | Falsas alarmas | Phishing escapados |
|---:|---:|---:|---:|---:|---:|
| 0,20 | 61,93 % | 82,23 % | 70,65 % | 8.511 | 2.992 |
| 0,25 | 70,75 % | 77,02 % | 73,75 % | 5.363 | 3.870 |
| 0,30 | 74,64 % | 74,60 % | 74,62 % | 4.268 | 4.277 |
| 0,35 | 80,06 % | 71,54 % | 75,56 % | 3.000 | 4.793 |
| 0,40 | 83,51 % | 69,22 % | 75,70 % | 2.301 | 5.184 |
| 0,45 | 86,35 % | 67,29 % | 75,64 % | 1.791 | 5.508 |
| 0,50 (actual) | 89,13 % | 65,41 % | 75,45 % | 1.344 | 5.825 |
| 0,55 | 91,29 % | 63,69 % | 75,04 % | 1.023 | 6.114 |
| 0,60 | 93,00 % | 62,19 % | 74,54 % | 788 | 6.367 |

![Umbral](figs/02_umbral.png)

## 5. Importancia de las features (LightGBM)

| Feature | % de la importancia |
|---|---:|
| `tld` | 33,82 % |
| `n_digits` | 32,72 % |
| `name_length` | 6,19 % |
| `n_hyphens` | 5,36 % |
| `subdomain_length` | 3,91 % |
| `brand_in_name` | 3,75 % |
| `brand_not_registrable` | 3,21 % |
| `vowel_ratio` | 3,03 % |
| `domain_label_length` | 2,85 % |
| `domain_label_entropy` | 2,83 % |
| `n_suspicious_words` | 1,04 % |
| `digit_ratio` | 0,60 % |
| `n_subdomains` | 0,46 % |
| `max_digit_run` | 0,20 % |
| `is_punycode` | 0,03 % |
| `is_ip` | 0,00 % |

![Importancia](figs/02_importancia.png)
