#!/usr/bin/env bash
# TFI stage 11: the API with 1, 3 and 5 FIXED replicas (HPA off) x 1, 2, 5 and
# 10 concurrent requests, in the current kubectl context. Pause the stream
# first (it competes for the API). Results: loadtest/results/api_*.txt and
# api_matrix.jsonl. The HPA is turned back on at the end, even on failure.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${OUT:-loadtest/results}"
REPLICAS="${REPLICAS:-1 3 5}"
BATCH="${BATCH:-10}"
LEVELS="${LEVELS:-1,2,5,10}"
mkdir -p "$OUT"
echo "kubectl context: $(kubectl config current-context)"

restore_hpa() {
  helm upgrade phishing helm/charts/phishing --reuse-values --set api.autoscaling.enabled=true --wait --timeout 5m
}
trap restore_hpa EXIT

kubectl create configmap k6-phishing --from-file=loadtest/phishing-api.js --dry-run=client -o yaml | kubectl apply -f -
kubectl create configmap k6-domains --from-file=domains.txt=loadtest/domains.txt --dry-run=client -o yaml | kubectl apply -f -

for n in $REPLICAS; do
  echo "=== $n replica(s) ==="
  helm upgrade phishing helm/charts/phishing --reuse-values \
    --set api.autoscaling.enabled=false --set api.replicaCount="$n" --wait --timeout 5m
  kubectl rollout status deploy/phishing-api --timeout=5m
  kubectl delete job k6-phishing --ignore-not-found --wait
  sed -e "s/__LABEL__/replicas=$n/" -e "s/__BATCH__/$BATCH/" -e "s/__LEVELS__/$LEVELS/" \
    loadtest/phishing-k6-job.yaml | kubectl apply -f -
  kubectl wait --for=condition=complete job/k6-phishing --timeout=15m || echo "k6 job did not complete (threshold failed?)"
  kubectl logs job/k6-phishing | tee "$OUT/api_replicas_${n}_batch_${BATCH}.txt"
done

grep -h '^{' "$OUT"/api_replicas_*.txt > "$OUT/api_matrix.jsonl"
echo "results: $OUT/api_matrix.jsonl"
