#!/usr/bin/env bash
# Local GitOps environment: a kind cluster + Argo CD watching this repo on GitHub.
#
#   ./scripts/gitops_up.sh        # create (safe to run again)
#   ./scripts/gitops_down.sh      # delete the cluster
#
# Needs: docker, kind, kubectl. Uses its own cluster ("jobtrail"); other clusters are untouched.
set -euo pipefail

CLUSTER=jobtrail
CONTEXT="kind-${CLUSTER}"
ARGOCD_VERSION=v3.6.7
cd "$(dirname "$0")/.."

if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --wait 120s
fi
k() { kubectl --context "$CONTEXT" "$@"; }

echo "==> Argo CD ${ARGOCD_VERSION}"
k create namespace argocd --dry-run=client -o yaml | k apply -f -
k apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
k -n argocd rollout status deploy/argocd-server --timeout=300s
k -n argocd rollout status deploy/argocd-repo-server --timeout=300s
k -n argocd rollout status statefulset/argocd-application-controller --timeout=300s

echo "==> Database secret (generated here, never committed to Git)"
k create namespace jobtrail --dry-run=client -o yaml | k apply -f -
if ! k -n jobtrail get secret jobtrail-db >/dev/null 2>&1; then
  k -n jobtrail create secret generic jobtrail-db --from-literal=password="$(openssl rand -hex 16)"
fi

echo "==> Application: Argo CD now deploys whatever main says"
k apply -f deploy/argocd/jobtrail.yaml

cat <<MSG

Argo CD UI:   kubectl --context $CONTEXT -n argocd port-forward svc/argocd-server 8443:443
              https://localhost:8443  (user: admin)
Password:     kubectl --context $CONTEXT -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
JobTrail API: kubectl --context $CONTEXT -n jobtrail port-forward svc/jobtrail-api 8080:8000
              http://localhost:8080/docs
MSG
