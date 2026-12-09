"""Test that pipelines changed since upstream main have a new changelog entry.

Set ``CHANGELOG_REPO_URL`` to read ``main`` from another repository.
"""

import os
import subprocess
from pathlib import Path

import pytest

DPATH_ROOT = Path(__file__).resolve().parents[2]
DNAME_PIPELINES = "pipelines"
FNAME_README = "README.md"
DEFAULT_REPO_URL = "https://github.com/neurodatascience/nipoppy-pipeline-configs.git"


def _git(*args: str) -> subprocess.CompletedProcess:
    """Run a git command in the repository root."""
    return subprocess.run(
        ["git", "-C", str(DPATH_ROOT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _merge_base() -> tuple[str | None, str | None]:
    """Return the merge base of HEAD and upstream main, or None and a skip reason."""
    repo_url = os.environ.get("CHANGELOG_REPO_URL", DEFAULT_REPO_URL)
    # ls-remote only reads from the remote: the local repo is left unchanged.
    result = _git("ls-remote", repo_url, "refs/heads/main")
    if result.returncode != 0 or not result.stdout.strip():
        return None, f"Couldn't read main from {repo_url}: {result.stderr.strip()}"
    base_ref = result.stdout.split()[0]
    if _git("cat-file", "-e", f"{base_ref}^{{commit}}").returncode != 0:
        return None, (
            f"main of {repo_url} is at {base_ref}, which isn't in the local "
            "repo. Fetch it (e.g. git fetch upstream) to run this test."
        )
    result = _git("merge-base", base_ref, "HEAD")
    if result.returncode != 0:
        return None, f"No merge base of {base_ref} and HEAD: {result.stderr.strip()}"
    return result.stdout.strip(), None


def _changed_pipelines(merge_base: str) -> list[str]:
    """Return the pipelines changed since ``merge_base``, excluding README-only edits.

    Pipelines added or deleted since ``merge_base`` are excluded too.
    """
    changed_files = _git(
        "diff", "--name-only", merge_base, "--", DNAME_PIPELINES
    ).stdout.splitlines()
    pipelines = set()
    for path in changed_files:
        parts = path.split("/")
        # pipelines/<type>/<name>-<version>/<file>
        if len(parts) < 4 or parts[-1] == FNAME_README:
            continue
        pipelines.add("/".join(parts[:3]))
    return sorted(
        dpath
        for dpath in pipelines
        if (DPATH_ROOT / dpath).is_dir()
        and _git("cat-file", "-e", f"{merge_base}:{dpath}/{FNAME_README}").returncode
        == 0
    )


def _changelog_bullets(readme: str) -> set[str]:
    """Return the bullet lines of the ``## Changelog`` section of ``readme``."""
    bullets = set()
    in_changelog = False
    for line in readme.splitlines():
        if line.startswith("## "):
            in_changelog = line.strip() == "## Changelog"
        elif in_changelog and line.startswith("- "):
            bullets.add(line.strip())
    return bullets


def _params():
    merge_base, skip_reason = _merge_base()
    if merge_base is None:
        return [pytest.param(None, None, marks=pytest.mark.skip(reason=skip_reason))]
    dpaths = _changed_pipelines(merge_base)
    if not dpaths:
        skip_reason = f"No existing pipeline changed since {merge_base}."
        return [pytest.param(None, None, marks=pytest.mark.skip(reason=skip_reason))]
    return [pytest.param(dpath, merge_base, id=dpath) for dpath in dpaths]


@pytest.mark.parametrize("dpath_pipeline,merge_base", _params())
def test_changelog_has_new_entry(dpath_pipeline: str, merge_base: str):
    """Check that the README changelog of a changed pipeline has a new bullet."""
    fpath_readme = f"{dpath_pipeline}/{FNAME_README}"
    old_readme = _git("show", f"{merge_base}:{fpath_readme}").stdout
    new_readme = (DPATH_ROOT / fpath_readme).read_text()
    assert _changelog_bullets(new_readme) - _changelog_bullets(old_readme), (
        f"{dpath_pipeline} changed, but its README changelog has no new entry. "
        "Add a bullet under the topmost ### vN heading, linking the pull request."
    )
