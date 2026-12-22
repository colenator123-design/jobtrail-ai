#!/usr/bin/env bash
# Delete the local GitOps cluster created by gitops_up.sh (the Docker Compose stack is not affected).
set -euo pipefail
kind delete cluster --name jobtrail
