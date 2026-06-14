{{/* Common labels */}}
{{- define "infra-act.labels" -}}
app.kubernetes.io/name: infra-act
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: infra-act
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{/* Namespace */}}
{{- define "infra-act.namespace" -}}
{{- .Values.global.namespace | default "infra-act" -}}
{{- end -}}

{{/* nodeSelector block as inline yaml */}}
{{- define "infra-act.nodeSelector" -}}
{{- toYaml .Values.hardware.nodeSelector | nindent 8 }}
{{- end -}}
