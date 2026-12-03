{{/*
Fully qualified name. If the release name already contains the chart name
(e.g. "helm install phishing ..."), use it as-is to avoid "phishing-phishing".
*/}}
{{- define "phishing.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/* Image of our processes; the tag is required (never latest). */}}
{{- define "phishing.image" -}}
{{ .Values.image.repository }}:{{ required "image.tag: the image built for a commit (never latest)" .Values.image.tag }}
{{- end -}}

{{/* Database connection, with the password from the PostgreSQL Secret. */}}
{{- define "phishing.databaseEnv" -}}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.postgres }}
      key: password
- name: DATABASE_URL
  value: "postgresql://{{ .Values.database.user }}:$(POSTGRES_PASSWORD)@{{ .Values.database.host }}:5432/{{ .Values.database.name }}"
{{- end -}}

{{/* The model registry: a node directory (k3d) or an emptyDir filled from the bucket (GKE). */}}
{{- define "phishing.registryVolume" -}}
- name: registry
{{- if .Values.model.hostPath }}
  hostPath:
    path: {{ .Values.model.hostPath }}
    type: Directory
{{- else if .Values.model.bucket }}
  emptyDir: {}
{{- else }}
{{- fail "set model.hostPath (k3d) or model.bucket (GKE)" }}
{{- end }}
{{- end -}}

{{/* GKE: init container that downloads model.version from the bucket (no keys: Workload Identity). */}}
{{- define "phishing.fetchModel" -}}
{{- if and .Values.model.bucket (not .Values.model.hostPath) }}
initContainers:
  - name: fetch-model
    image: {{ include "phishing.image" . }}
    imagePullPolicy: {{ .Values.image.pullPolicy }}
    command:
      - python
      - -m
      - service.gcs_fetch
      - --bucket={{ .Values.model.bucket }}
      - --dest=/registry
      - --strip=registry/
      - registry/{{ required "model.version: an explicit registry version" .Values.model.version }}/model.joblib
      - registry/{{ .Values.model.version }}/metadata.json
    volumeMounts:
      - name: registry
        mountPath: /registry
{{- end }}
{{- end -}}
