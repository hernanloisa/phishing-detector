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

{{/* The model registry, read-only. */}}
{{- define "phishing.registryVolume" -}}
- name: registry
  hostPath:
    path: {{ required "model.hostPath: where the registry is on the node" .Values.model.hostPath }}
    type: Directory
{{- end -}}
