# Etapa 7 — Infraestructura en GCP

El servicio se despliega en Google Cloud con Terraform. Código: `terraform/envs/phishing/` (ambiente del TFI), el módulo `terraform/modules/gke/` del template (con Workload Identity agregado) y el chart `helm/charts/phishing/` en modo GKE. Los comandos están en el Makefile (`phishing-gke-*`).

## 1. Qué se crea

El ambiente **reutiliza los módulos del template** (`network`, `artifact-registry` y `gke`) y agrega lo propio del caso.

| Recurso | Detalle | ¿Cobra? |
|---|---|---|
| APIs del proyecto | GKE, Artifact Registry, Storage, IAM, Billing Budgets; `disable_on_destroy = false` para no afectar las clases | no |
| Red | VPC, subred y reglas de firewall del módulo del template, prefijo `phishing` | no |
| Artifact Registry | repositorio propio `phishing`, separado del de las clases | prácticamente no (la imagen comprimida pesa 175 MB, dentro del nivel gratuito) |
| Bucket del registro de modelos | `<proyecto>-phishing-registry`: acceso público bloqueado, acceso uniforme y **versionado de objetos** | centavos (103 MB) |
| Cuenta de servicio `phishing-runtime` | **solo lectura** del bucket (`storage.objectViewer`) | no |
| Alerta de presupuesto | 20 USD por mes, avisos al 50, 90 y 100% | no |
| **Cluster GKE** (solo con `enable_gke=true`) | zonal (`us-central1-a`), nodos `e2-standard-2`, de 1 a 3 nodos, **Workload Identity** | **sí, mientras existe** |

Nada específico del proyecto queda en el código: el ID del proyecto y la cuenta de facturación van en `phishing.tfvars`, y el bucket del estado en `backend.hcl`. Los dos están ignorados por git; solo se suben los `.example`. El estado de Terraform se guarda en el bucket `-tfstate` de las clases, con su propio prefijo.

## 2. Identidad sin llaves: Workload Identity

Los pods necesitan leer el bucket. La opción insegura sería descargar una llave JSON de una cuenta de servicio y guardarla como Secret: una credencial que no expira y que puede filtrarse. Con **Workload Identity**, la cuenta de servicio de Kubernetes `default/phishing` actúa como la cuenta de Google `phishing-runtime`, **sin ninguna llave**. Es la misma idea que el OIDC sin llaves del CI del template.

- El módulo `gke` del template recibió una variable opcional, `workload_identity_project`. Vacía (por defecto), se comporta como antes: los ambientes de las clases no cambian y siguen validando.
- Terraform autoriza **exactamente** a `default/phishing` (`roles/iam.workloadIdentityUser`), y solo mientras existe el cluster.
- Mínimo privilegio: `phishing-runtime` puede **leer** ese bucket y nada más.

## 3. El modelo llega desde el bucket

En GKE, antes de arrancar, la API y el Job de migración bajan del bucket **solo** la versión de `model.version`, y el consumidor baja la lista de dominios conocidos. Lo hace un contenedor de inicio con nuestra propia imagen (`service/gcs_fetch.py`):
- pide un token de corta duración al servidor de metadatos, con la identidad del pod;
- descarga con la API de Cloud Storage, sin SDK;
- escribe a un archivo temporal y lo renombra al terminar, para que una descarga cortada nunca deje un modelo a medio escribir.

En k3d sigue el `hostPath`. El chart elige según el valor: con `model.hostPath` usa el disco del nodo, con `model.bucket` la descarga. Sin ninguno de los dos, no renderiza.

El Job de migración pasó a `post-install,pre-upgrade`: en una actualización corre **antes** de cambiar la API; en la primera instalación corre justo después, porque necesita el ServiceAccount que crea la misma instalación.

## 4. Prueba en GKE (5/12/2026)

Con `make phishing-gke-on`, `phishing-gke-push`, `phishing-gke-secrets` y `phishing-gke-deploy MODEL_VERSION=v20261130_211552`:

- **Imagen con el tag del commit** (`97cb57d`), publicada en Artifact Registry y descargada por los pods.
- **Workload Identity funcionando:** `fetch-model` bajó del bucket `model.joblib` (1.074.582 bytes) y `metadata.json` (4.857 bytes), sin llaves en el cluster.
- **API con 2 réplicas** (mínimo del HPA) y el HPA midiendo CPU (29% contra un objetivo de 60%).
- **Mismos scores** que en la máquina, en Docker y en k3d: 0,0021 para `mail.google.com` y 0,9993 para `galicia-seguridad-login.xyz`.
- El Job activó `v20261130_211552` en la base.
- El flujo de CT corrió en el cluster y guardó **20.280** predicciones de `stream`. El consumidor arrancó antes que certstream y **reconectó solo** a los 2 y 4 segundos.
- PostgreSQL con su disco persistente (`standard-rwo`, 2 GiB) en `Bound`.

**Detalle de la primera instalación:** `phishing-enrich` se reinició 3 veces con `relation "predictions" does not exist`. Arrancó antes de que el Job creara las tablas y Kubernetes lo reinició hasta que existieron; después quedó estable. No afecta al servicio (la API y el consumidor no se reiniciaron). Mejora posible: que el enriquecimiento espere a la tabla en lugar de terminar con error.

## 5. Costos

| Concepto | Costo |
|---|---|
| Recursos permanentes (red, bucket, repositorio, cuenta de servicio, presupuesto) | prácticamente 0 por mes |
| Plano de control del cluster zonal | 0 (crédito gratuito de GKE para un cluster zonal) |
| Nodo `e2-standard-2` | ~USD 0,07 por hora por nodo |
| **Sesión de prueba del 5/12** (~35 a 45 minutos, 1 nodo) | **~USD 0,05** |
| Cluster olvidado prendido | ~USD 1,6 por día por nodo (la alerta del 50% avisa mucho antes) |

**Apagado** (`make phishing-gke-off`): desinstala los charts, **borra el PVC** (si no, su disco quedaría huérfano y cobrando), destruye el cluster (`enable_gke=false`) y lista lo que quedó. En la sesión del 5/12: `3 destroyed`, ningún cluster y ningún disco del TFI. El target pasa `enable_gke=true` solo al encender: `phishing.tfvars` dice `false`, así que ningún otro `apply` prende el cluster sin querer.

## 6. Infraestructura efímera

El cluster se crea para trabajar o probar y se destruye al terminar. Lo que importa vive fuera de él:

| Qué | Dónde | ¿Sobrevive al apagado? |
|---|---|---|
| Infraestructura | Terraform, en git | sí |
| Despliegue | charts de Helm, en git | sí |
| Código | imagen con el tag del commit, en Artifact Registry | sí |
| Modelos | bucket del registro | sí |
| Estado de Terraform | bucket `-tfstate` | sí |
| Predicciones de la sesión | disco de PostgreSQL en el cluster | **no** |

Poder destruir y recrear el ambiente con un comando **prueba que es reproducible**: nada depende de algo configurado a mano. Recrearlo lleva unos 15 minutos.

## 7. Limitaciones

- **Los datos de la base se pierden al apagar.** Para el reentrenamiento (etapa 10) hay que exportar antes la muestra del flujo al bucket.
- **Reglas de firewall del módulo de red del template** abren SSH (22) y el 8080 a `0.0.0.0/0` para máquinas con las etiquetas `ssh` o `app-server`. Ningún nodo de GKE las tiene, así que no exponen nada, pero conviene restringirlas.
- **Los nodos usan la cuenta de servicio por defecto de Compute** con el alcance `cloud-platform` (así lo define el módulo del template). Los pods usan Workload Identity, pero una cuenta propia para los nodos, con permisos mínimos, sería mejor práctica.
- **Una sola zona:** si `us-central1-a` falla, el servicio no está. Un cluster regional cuesta más.
- **La alerta de presupuesto avisa, no frena:** no apaga nada sola.
- **La API no está expuesta a internet:** se accedió por `port-forward`. La exposición con Ingress (y su rate limit global) se decide junto con las pruebas de carga.
- **Provider de Google fijado en `~> 5.0`**, como el template, para reutilizar sus módulos. Hay versiones mayores más nuevas.
