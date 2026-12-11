# Common targets for the course repo template. Run them from the repo root.
# Nothing here touches a cloud account. `make` alone lists the targets.
#
# Variables you can override:  make build TAG=v1   make tf-validate TF=terraform
#   TAG          image tag for local builds            (default: local)
#   TF           tofu or terraform                     (default: tofu if installed)
#   K3D_CLUSTER  name of the local k3d cluster         (default: infra-cloud)
#   K6_IMAGE     docker fallback when k6 is not installed

PYTHON        ?= 3.12
TAG           ?= local
TF            ?= $(shell command -v tofu >/dev/null 2>&1 && echo tofu || echo terraform)
K3D_CLUSTER   ?= infra-cloud
K6_IMAGE      ?= grafana/k6:2.3.0
# Extra flags for k3d cluster create. Disk almost full (pods Pending with a
# disk-pressure taint)? Free space first; as a last resort use:
#   make k3d-up K3D_ARGS="--k3s-arg '--kubelet-arg=eviction-hard=imagefs.available<2%,nodefs.available<2%@all'"
K3D_ARGS      ?=
# Charts and images are discovered from the tree, so removing a folder
# (for example model/) does not break these targets.
CHARTS        := $(notdir $(wildcard helm/charts/*))
IMAGES        := $(foreach d,app model,$(if $(wildcard $(d)/Dockerfile),$(d)))
TF_ROOTS      := envs/dev envs/prod envs/phishing modules/network modules/vm modules/artifact-registry modules/gke
PYTEST        := uv run --python $(PYTHON) --with-requirements requirements.txt --with pytest --with httpx pytest -q

.DEFAULT_GOAL := help
.PHONY: help doctor test test-app test-model \
        build build-app build-model \
        compose-up compose-down compose-reset \
        tf-fmt tf-validate helm-lint helm-template k3d-up k3d-images k3d-down loadtest clean

help: ## list the targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-20s %s\n", $$1, $$2}'

doctor: ## check the tools you need (run it first)
	@./scripts/doctor.sh

# --- tests -------------------------------------------------------------------
test: test-app test-model test-phishing ## every test suite

test-app: ## pytest of the servicio patron (class 1)
	cd app && $(PYTEST)

test-model: ## pytest of the example model server (model/)
	@if [ -d model ]; then cd model && $(PYTEST); else echo "skip: no model/ folder"; fi

# --- images ------------------------------------------------------------------
build: $(addprefix build-,$(IMAGES)) ## docker build of every image (tag TAG, default local)

build-app: ## app:TAG (servicio patron)
	docker build -t app:$(TAG) ./app

build-model: ## model:TAG
	docker build -t model:$(TAG) ./model

# --- docker compose ----------------------------------------------------------
compose-up: ## servicio patron on :8080 (waits until healthy)
	docker compose -f compose/docker-compose.yml up -d --build --wait

compose-down: ## stop it, KEEP the data volume
	docker compose -f compose/docker-compose.yml down

compose-reset: ## stop it and DELETE its data volume
	docker compose -f compose/docker-compose.yml down -v

# --- terraform / opentofu -----------------------------------------------------
tf-fmt: ## tofu|terraform fmt -check (TF=...)
	cd terraform && $(TF) fmt -recursive -check

tf-validate: ## init -backend=false + validate on every root (offline)
	@set -e; for r in $(TF_ROOTS); do \
	  echo "== $$r"; \
	  (cd terraform/$$r && $(TF) init -backend=false -input=false >/dev/null && $(TF) validate); \
	done

# --- helm / kubernetes ---------------------------------------------------------
helm-lint: ## helm lint of every chart, GKE values and k3s values
	@set -e; for c in $(CHARTS); do \
	  helm lint helm/charts/$$c; \
	  helm lint helm/charts/$$c -f helm/charts/$$c/values-k3s.yaml; \
	done

helm-template: ## render every chart (no cluster needed)
	@set -e; for c in $(CHARTS); do \
	  helm template $$c helm/charts/$$c > /dev/null; \
	  helm template $$c helm/charts/$$c -f helm/charts/$$c/values-k3s.yaml > /dev/null; \
	  echo "ok: $$c"; \
	done

k3d-up: ## local Kubernetes (k3s in docker), 1 server + 1 agent
	k3d cluster create $(K3D_CLUSTER) --agents 1 --wait $(K3D_ARGS)

k3d-images: build ## build and copy the images into the k3d cluster
	k3d image import $(addsuffix :$(TAG),$(IMAGES)) -c $(K3D_CLUSTER)

k3d-down: ## delete the local cluster (and its volumes)
	k3d cluster delete $(K3D_CLUSTER)

# --- load test ----------------------------------------------------------------
# Examples: make loadtest TARGET=model MODEL_URL=http://localhost:8081 SLEEP=0.05
loadtest: ## k6 against localhost (docker grafana/k6 if k6 is not installed)
	@envs="-e TARGET=$(or $(TARGET),servicio-patron) -e SLEEP=$(or $(SLEEP),1)"; \
	[ -n "$(MODEL_URL)" ] && envs="$$envs -e MODEL_URL=$(MODEL_URL)"; \
	[ -n "$(SERVICIO_PATRON_URL)" ] && envs="$$envs -e SERVICIO_PATRON_URL=$(SERVICIO_PATRON_URL)"; \
	if command -v k6 >/dev/null 2>&1; then k6 run $$envs loadtest/k6-script.js; \
	else docker run --rm --network host -v "$$PWD/loadtest:/scripts:ro" $(K6_IMAGE) run $$envs /scripts/k6-script.js; fi

clean: ## delete caches and local terraform dirs (never your data)
	find . -name "__pycache__" -o -name ".pytest_cache" -o -name ".ruff_cache" | xargs rm -rf
	for r in $(TF_ROOTS); do rm -rf terraform/$$r/.terraform; done

# --- TFI: phishing service (phishing/) ----------------------------------------
# Stage 1 runs on your machine: it needs data/raw/, which is never in git.
PHISHING_PY := uv run --python $(PYTHON) --with-requirements requirements.txt --with-requirements requirements-analysis.txt
.PHONY: test-phishing phishing-data phishing-explore phishing-bias phishing-report phishing-dataset phishing-stage1

test-phishing: ## pytest of the phishing service (TFI)
	cd phishing && $(PHISHING_PY) --with pytest --with httpx pytest -q

phishing-data: ## TFI stage 1: download PhiUSIIL with ucimlrepo into data/raw/
	cd phishing && $(PHISHING_PY) python -m analysis.download_dataset

phishing-explore: ## TFI stage 1: per-class exploration -> docs/tfi/reportes/
	cd phishing && $(PHISHING_PY) python -m analysis.explore

phishing-bias: ## TFI stage 1: shortcut models and invariance tests
	cd phishing && $(PHISHING_PY) python -m analysis.bias_test

phishing-report: ## TFI stage 1: readable report and charts from the JSON results
	cd phishing && $(PHISHING_PY) python -m analysis.report

phishing-dataset: ## TFI stage 1: domain-level dataset into data/processed/
	cd phishing && $(PHISHING_PY) python -m analysis.build_dataset

phishing-stage1: test-phishing phishing-explore phishing-bias phishing-report phishing-dataset ## TFI stage 1: everything after the download

# Stage 2 also runs on your machine: it needs data/processed/ and registry/.
.PHONY: phishing-umbrella phishing-combine phishing-structure phishing-train phishing-tune phishing-model-report phishing-ablation phishing-stage2

phishing-umbrella: ## TFI stage 2: download the Cisco Umbrella top-1M list into data/raw/umbrella/
	cd phishing && $(PHISHING_PY) python -m analysis.download_umbrella

phishing-combine: ## TFI stage 2: add Umbrella legitimate subdomains -> combined dataset
	cd phishing && $(PHISHING_PY) python -m analysis.add_umbrella

phishing-structure: ## TFI stage 2: structure shortcut on the combined dataset
	cd phishing && $(PHISHING_PY) python -m analysis.structure_bias

phishing-train: ## TFI stage 2: train LightGBM with default params and save a version
	cd phishing && $(PHISHING_PY) python -m training.train --algorithm lightgbm

phishing-tune: ## TFI stage 2: grouped 5-fold CV, then train and save the best LightGBM
	cd phishing && $(PHISHING_PY) python -m training.tune --algorithm lightgbm

phishing-model-report: ## TFI stage 2: versions, threshold and importance report
	cd phishing && $(PHISHING_PY) python -m analysis.model_report

phishing-ablation: ## TFI stage 2: retrain without tld / digit features and compare
	cd phishing && $(PHISHING_PY) python -m analysis.ablation

phishing-stage2: test-phishing phishing-combine phishing-structure phishing-tune phishing-model-report phishing-ablation ## TFI stage 2: everything after the Umbrella download

# Stage 3: the API, with an explicit model version (never "latest").
.PHONY: phishing-serve

phishing-serve: ## TFI stage 3: run the API (make phishing-serve MODEL_VERSION=v... API_KEYS=name=key)
	@test -n "$(MODEL_VERSION)" -a -n "$(API_KEYS)" || { echo "usage: make phishing-serve MODEL_VERSION=<registry version> API_KEYS=<client>=<key>"; exit 1; }
	cd phishing && MODEL_VERSION=$(MODEL_VERSION) API_KEYS=$(API_KEYS) $(PHISHING_PY) python -m service.api

# Stage 4: PostgreSQL. Local database with Compose (needs POSTGRES_PASSWORD);
# migrate/summary need DATABASE_URL; the chart is checked without a cluster.
PHISHING_COMPOSE := docker compose -f compose/docker-compose.phishing.yml
.PHONY: phishing-db-up phishing-db-down phishing-db-migrate phishing-db-summary phishing-chart-lint

phishing-db-up: ## TFI stage 4: start the local PostgreSQL (export POSTGRES_PASSWORD first)
	$(PHISHING_COMPOSE) up -d --wait

phishing-db-down: ## TFI stage 4: stop it, keeping the data (down -v would delete it)
	$(PHISHING_COMPOSE) down

phishing-db-migrate: ## TFI stage 4: apply db/schema.sql to DATABASE_URL (idempotent)
	cd phishing && $(PHISHING_PY) python -m db.migrate

phishing-db-summary: ## TFI stage 4: versions, stored predictions and anticipation
	cd phishing && $(PHISHING_PY) python -m db.storage summary

phishing-chart-lint: ## TFI stage 4: lint the PostgreSQL chart for GKE and k3d
	helm lint helm/charts/phishing-postgres
	helm lint helm/charts/phishing-postgres -f helm/charts/phishing-postgres/values-k3s.yaml

# Stage 5: the Certificate Transparency stream. certstream runs in Compose
# (make phishing-db-up starts it too); the API must be running for the consumer.
.PHONY: phishing-known-domains phishing-stream phishing-enrich

phishing-known-domains: ## TFI stage 5: known registrable domains (Umbrella) the stream skips
	cd phishing && $(PHISHING_PY) python -m analysis.known_domains

phishing-stream: ## TFI stage 5: CT consumer -> API (make phishing-stream API_KEY=...)
	@test -n "$(API_KEY)" || { echo "usage: make phishing-stream API_KEY=<key of the certstream client>"; exit 1; }
	cd phishing && API_KEY=$(API_KEY) $(PHISHING_PY) python -m stream.consumer

phishing-enrich: ## TFI stage 5: DNS enrichment of the flagged stream domains (needs DATABASE_URL)
	cd phishing && $(PHISHING_PY) python -m stream.enrich

# Stage 6: the whole service on a local k3d cluster. registry/ and
# data/processed/ of this repo are mounted on every node (values-k3s.yaml).
#   make phishing-k3d-up phishing-k3d-secrets phishing-k3d-deploy MODEL_VERSION=v...
PHISHING_K3D := phishing
.PHONY: phishing-image phishing-k3d-up phishing-k3d-secrets phishing-k3d-deploy phishing-k3d-down

phishing-image: ## TFI stage 6: build the phishing image (phishing:local)
	docker build -t phishing:local phishing/

phishing-k3d-up: phishing-image ## TFI stage 6: k3d cluster with the registry mounted, image imported
	k3d cluster create $(PHISHING_K3D) --agents 1 --wait -v "$(CURDIR)/registry:/mnt/phishing/registry@all" -v "$(CURDIR)/data/processed:/mnt/phishing/known@all"
	k3d image import phishing:local -c $(PHISHING_K3D)

phishing-k3d-secrets: ## TFI stage 6: random secrets, created only if missing (never rotated by accident)
	@kubectl get secret phishing-postgres >/dev/null 2>&1 || kubectl create secret generic phishing-postgres --from-literal=password="$$(openssl rand -hex 24)"
	@kubectl get secret phishing-api-keys >/dev/null 2>&1 || { stream=$$(openssl rand -hex 16); kubectl create secret generic phishing-api-keys --from-literal=api-keys="dev=$$(openssl rand -hex 16),certstream=$$stream" --from-literal=stream-key="$$stream"; }
	@echo "dev key: kubectl get secret phishing-api-keys -o jsonpath='{.data.api-keys}' | base64 -d"

phishing-k3d-deploy: ## TFI stage 6: PostgreSQL, then the service (make phishing-k3d-deploy MODEL_VERSION=v...)
	@test -n "$(MODEL_VERSION)" || { echo "usage: make phishing-k3d-deploy MODEL_VERSION=<registry version>"; exit 1; }
	helm upgrade --install phishing-postgres helm/charts/phishing-postgres -f helm/charts/phishing-postgres/values-k3s.yaml --wait --timeout 3m
	helm upgrade --install phishing helm/charts/phishing -f helm/charts/phishing/values-k3s.yaml --set model.version=$(MODEL_VERSION) --wait --timeout 5m

phishing-k3d-down: ## TFI stage 6: delete the local cluster (and its volumes)
	k3d cluster delete $(PHISHING_K3D)

# Stage 7: the service on GKE. Every value comes from the Terraform outputs.
#   make phishing-gke-on                 COSTS MONEY from here (the cluster)
#   make phishing-gke-push               image phishing:<commit> to Artifact Registry
#   make phishing-gke-secrets phishing-gke-deploy MODEL_VERSION=v...
#   make phishing-gke-off                uninstall, delete the PVC, destroy the cluster
PHISHING_TFDIR := terraform/envs/phishing
PHISHING_OUT = cd $(PHISHING_TFDIR) && terraform output -raw
PHISHING_AR = $(shell $(PHISHING_OUT) artifact_registry_url)
PHISHING_BUCKET = $(shell $(PHISHING_OUT) registry_bucket)
PHISHING_SA = $(shell $(PHISHING_OUT) runtime_service_account)
IMAGE_TAG ?= $(shell git rev-parse --short HEAD)
PHISHING_ON_GKE = @kubectl config current-context | grep -q '^gke_' || { echo "kubectl is not pointing at GKE: run make phishing-gke-on first"; exit 1; }
.PHONY: phishing-gke-on phishing-gke-push phishing-gke-secrets phishing-gke-deploy phishing-gke-off

phishing-gke-on: ## TFI stage 7: COSTS MONEY. Create the GKE cluster and point kubectl at it
	cd $(PHISHING_TFDIR) && terraform apply -var-file=phishing.tfvars -var enable_gke=true
	$$(cd $(PHISHING_TFDIR) && terraform output -raw gke_get_credentials)

phishing-gke-push: ## TFI stage 7: build and push phishing:<commit sha> to Artifact Registry
	gcloud auth configure-docker us-central1-docker.pkg.dev --quiet
	docker build -t $(PHISHING_AR)/phishing:$(IMAGE_TAG) phishing/
	docker push $(PHISHING_AR)/phishing:$(IMAGE_TAG)

phishing-gke-secrets: ## TFI stage 7: random secrets in GKE, created only if missing
	$(PHISHING_ON_GKE)
	@kubectl get secret phishing-postgres >/dev/null 2>&1 || kubectl create secret generic phishing-postgres --from-literal=password="$$(openssl rand -hex 24)"
	@kubectl get secret phishing-api-keys >/dev/null 2>&1 || { stream=$$(openssl rand -hex 16); kubectl create secret generic phishing-api-keys --from-literal=api-keys="dev=$$(openssl rand -hex 16),certstream=$$stream" --from-literal=stream-key="$$stream"; }

phishing-gke-deploy: ## TFI stage 7: PostgreSQL + the service on GKE (MODEL_VERSION=v...)
	$(PHISHING_ON_GKE)
	@test -n "$(MODEL_VERSION)" || { echo "usage: make phishing-gke-deploy MODEL_VERSION=<registry version>"; exit 1; }
	helm upgrade --install phishing-postgres helm/charts/phishing-postgres --wait --timeout 5m
	helm upgrade --install phishing helm/charts/phishing --wait --timeout 10m --set model.version=$(MODEL_VERSION) --set image.repository=$(PHISHING_AR)/phishing --set image.tag=$(IMAGE_TAG) --set model.bucket=$(PHISHING_BUCKET) --set knownDomains.bucket=$(PHISHING_BUCKET) --set serviceAccount.gcpServiceAccount=$(PHISHING_SA)

phishing-gke-off: ## TFI stage 7: STOPS THE COST. Uninstall, delete the PVC (its disk), destroy the cluster
	$(PHISHING_ON_GKE)
	-helm uninstall phishing --wait
	-helm uninstall phishing-postgres --wait
	-kubectl delete pvc data-phishing-postgres-0 --wait=true
	cd $(PHISHING_TFDIR) && terraform apply -var-file=phishing.tfvars -var enable_gke=false
	gcloud container clusters list
	gcloud compute disks list

# --- TFI stage 9: observability (kube-prometheus-stack) ------------------------
# Installs in the CURRENT kubectl context: k3d is free; on GKE it uses the nodes you already pay for.
KPS_VERSION := 91.9.0
OBS_NS      := observability
.PHONY: phishing-obs-up phishing-obs-dashboards phishing-obs-ui phishing-obs-down

phishing-obs-up: ## TFI stage 9: Prometheus + Grafana in the current cluster, then the dashboards
	@echo "kubectl context: $$(kubectl config current-context)"
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
	helm repo update prometheus-community
	helm upgrade --install kube-prom prometheus-community/kube-prometheus-stack --version $(KPS_VERSION) -n $(OBS_NS) --create-namespace -f observability/kube-prometheus-stack-values.yaml --wait --timeout 10m
	$(MAKE) phishing-obs-dashboards

phishing-obs-dashboards: ## TFI stage 9: (re)load observability/dashboards/*.json into Grafana
	@for f in observability/dashboards/*.json; do kubectl create configmap "dash-$$(basename "$$f" .json)" -n $(OBS_NS) --from-file="$$f" --dry-run=client -o yaml | kubectl label --local -f - grafana_dashboard=1 -o yaml | kubectl apply -f -; done

phishing-obs-ui: ## TFI stage 9: Grafana on :3000 and Prometheus on :9090 (Ctrl+C stops both)
	@echo "Grafana user admin, password: $$(kubectl -n $(OBS_NS) get secret kube-prom-grafana -o jsonpath='{.data.admin-password}' | base64 -d)"
	kubectl -n $(OBS_NS) port-forward svc/kube-prom-grafana 3000:80 & kubectl -n $(OBS_NS) port-forward svc/kube-prom-kube-prometheus-prometheus 9090:9090 & wait

phishing-obs-down: ## TFI stage 9: uninstall the stack (Helm leaves the CRDs, which is harmless)
	-helm uninstall kube-prom -n $(OBS_NS) --wait
	-kubectl delete namespace $(OBS_NS)

# --- TFI stage 10: retraining ------------------------------------------------
.PHONY: phishing-feeds phishing-challenge phishing-model-activate

phishing-feeds: ## TFI stage 10: late labels from the phishing feeds into DATABASE_URL (FEEDS_ARGS=--baseline the first time)
	@test -n "$(DATABASE_URL)" || { echo "export DATABASE_URL first"; exit 1; }
	cd phishing && FEEDS_CACHE_DIR=../data/raw/feeds $(PHISHING_PY) python -m labels.feeds $(FEEDS_ARGS)

phishing-challenge: ## TFI stage 10: train a challenger on the latest ct_ds*.csv and promote it only if it wins (needs DATABASE_URL)
	@test -n "$(DATABASE_URL)" || { echo "export DATABASE_URL first"; exit 1; }
	cd phishing && $(PHISHING_PY) python -m training.challenge

phishing-model-activate: ## TFI stage 10: activate VERSION and redeploy with it; an older VERSION is the rollback (k3d: registry/ is mounted)
	@test -n "$(VERSION)" || { echo "usage: make phishing-model-activate VERSION=v..."; exit 1; }
	@test -f registry/$(VERSION)/model.joblib || { echo "registry/$(VERSION) does not exist"; exit 1; }
	@test -n "$(DATABASE_URL)" || { echo "export DATABASE_URL first"; exit 1; }
	cd phishing && $(PHISHING_PY) python -m db.storage activate $(VERSION)
	helm upgrade phishing helm/charts/phishing --reuse-values --set model.version=$(VERSION) --wait --timeout 5m
	@echo "active: $(VERSION). Rollback: make phishing-model-activate VERSION=<previous version>"

# --- TFI stage 12: the report -------------------------------------------------
.PHONY: phishing-informe

phishing-informe: ## TFI stage 12: docs/tfi/informe.md -> informe.pdf (pandoc + Chromium, nothing to install)
	uv run --python $(PYTHON) --with pypandoc_binary==1.17 --with playwright==1.63.0 python scripts/informe_pdf.py
