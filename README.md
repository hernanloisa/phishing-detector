# Detector de dominios de phishing — primera capa

Trabajo Final Integrador · Infraestructura Tecnológica para Inteligencia Artificial.
Hernán Loisa · 2026.

## Qué es
Un servicio que analiza dominios **sin abrir la página** (la URL, los certificados que se emiten y los dominios recién registrados) y los clasifica como sospechosos o no.

- Lo consumen otros sistemas por API: filtros de correo, bots o extensiones del navegador.
- Procesa además un flujo continuo de dominios nuevos (Certificate Transparency).
- Se reentrena con datos nuevos y solo promueve un modelo si mejora al vigente.

## Cómo está organizado
El repositorio se generó desde el [template de la cátedra](https://github.com/dpetrocelli/infra-cloud-template). Sobre esa base se suma:

| Carpeta     | Qué contiene                                                       |
|-------------|--------------------------------------------------------------------|
| `phishing/` | El servicio del trabajo: API, entrenamiento y código compartido    |
| `docs/tfi/` | Documentación del trabajo: tareas, decisiones de diseño y reportes |
| `data/`     | Dataset local (no se versiona)                                     |

El resto de las carpetas (`terraform/`, `helm/`, `observability/`, `loadtest/`, `.github/workflows/`) provienen del template y se adapta al caso a lo largo del trabajo. 
La guía original del template se resguardo en [docs/README-template.md](docs/README-template.md).

## Tecnologías
Python · scikit-learn · LightGBM · FastAPI · PostgreSQL · Docker · Kubernetes (k3d en local, GKE en la nube) · Helm · Terraform · GitHub Actions con OIDC · Prometheus y Grafana.

## Datos
Prasad, A. & Chandra, S. (2024). *PhiUSIIL Phishing URL (Website)* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.1016/j.cose.2023.103545 — CC BY 4.0.

## Estado
🚧 En construcción. El avance por etapas está en [docs/tfi/tareas.md](docs/tfi/tareas.md).
