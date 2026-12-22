"""Guards for the GitOps setup (deploy/). Rendering and schema validation run in CI
with kubectl kustomize + kubeconform; these checks catch mistakes earlier."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
OVERLAY = DEPLOY / "k8s" / "overlays" / "local" / "kustomization.yaml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def test_overlay_pins_an_immutable_image_tag():
    text = OVERLAY.read_text()
    tags = re.findall(r"^    newTag: (\S+)$", text, flags=re.M)
    assert len(tags) == 1
    assert re.fullmatch(r"[0-9a-f]{40}", tags[0]), "deploy a commit SHA, not a moving tag"


def test_ci_tag_bump_matches_the_overlay_format():
    sed = re.search(r'sed -i -E "s/\^\((.+?)\)\.\*/', CI.read_text())
    assert sed, "deploy job must rewrite newTag"
    pattern = "^(" + sed.group(1) + ").*"
    updated = re.sub(pattern, r"\g<1>" + "a" * 40, OVERLAY.read_text(), flags=re.M)
    assert "newTag: " + "a" * 40 in updated


def test_no_secrets_in_git():
    for path in DEPLOY.rglob("*.yaml"):
        assert not re.search(r"^kind:\s*Secret\b", path.read_text(), flags=re.M), path


def test_argocd_watches_this_overlay_with_self_heal():
    app = (DEPLOY / "argocd" / "jobtrail.yaml").read_text()
    path = re.search(r"path: (\S+)", app).group(1)
    assert (ROOT / path / "kustomization.yaml").exists()
    assert "targetRevision: main" in app
    assert "prune: true" in app and "selfHeal: true" in app


def test_containers_are_hardened():
    for name in ("api.yaml", "migrate-job.yaml", "postgres.yaml"):
        text = (DEPLOY / "k8s" / "base" / name).read_text()
        containers = len(re.findall(r"^\s+- name: \S+\n\s+image:", text, flags=re.M))
        assert containers >= 1, name
        for setting in (
            "runAsNonRoot: true",
            "readOnlyRootFilesystem: true",
            "allowPrivilegeEscalation: false",
            "automountServiceAccountToken: false",
        ):
            assert setting in text, f"{name}: {setting}"
