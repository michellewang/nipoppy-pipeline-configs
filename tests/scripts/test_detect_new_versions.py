"""Test the pipeline version detection script."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml
from packaging.version import Version

DPATH_ROOT = Path(__file__).resolve().parents[2]

AVAILABLE_VERSIONS = ["20.2.7", "23.1.3", "24.1.1", "25.2.4"]

PIPELINE = {
    "name": "fmriprep",
    "pipeline-type": "processing",
    "github-repo": "nipreps/fmriprep",
    "version-source": "releases",
    "parser-type": "argparse",
    "parser-location": "fmriprep.cli.parser:_build_parser",
    "docker-image": "nipreps/fmriprep",
    "source-code-directory": "fmriprep",
}


def _load_detect_module():
    fpath_script = DPATH_ROOT / "scripts" / "detect_new_versions.py"
    spec = importlib.util.spec_from_file_location("detect_new_versions", fpath_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_detect_module()


def _write_pipeline_info(fp, existing_versions):
    pipeline = dict(PIPELINE)
    if existing_versions is not None:
        pipeline["existing-versions"] = existing_versions
    fp.write_text(yaml.safe_dump({"pipelines": [pipeline]}))


def _read_matrix(matrix_path):
    entries = []
    for line in matrix_path.read_text().splitlines():
        _, matrix_json = line.split("=", 1)
        entries.extend(json.loads(matrix_json))
    return entries


def test_get_latest_existing_version_returns_raw_string():
    version, raw = MODULE._get_latest_existing_version(
        {"existing-versions": ["20.2.7", "23.1.3", "24.1.1"]}
    )
    assert version == Version("24.1.1")
    assert raw == "24.1.1"


def test_get_latest_existing_version_ignores_unparseable_versions():
    version, raw = MODULE._get_latest_existing_version(
        {"existing-versions": ["20.2.7", "some-branch"]}
    )
    assert version == Version("20.2.7")
    assert raw == "20.2.7"


def test_get_latest_existing_version_none_when_empty():
    assert MODULE._get_latest_existing_version({"existing-versions": []}) == (
        None,
        None,
    )


def test_detect_new_versions_includes_reference_version(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["20.2.7", "23.1.3", "24.1.1"])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path)

    entries = _read_matrix(matrix_path)
    assert entries == [
        {
            **PIPELINE,
            "existing-versions": ["20.2.7", "23.1.3", "24.1.1"],
            "version": "25.2.4",
            "reference-version": "24.1.1",
        }
    ]


def test_detect_new_versions_omits_reference_version_when_no_existing(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, [])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path)

    entries = _read_matrix(matrix_path)
    assert len(entries) == 1
    assert entries[0]["version"] == "25.2.4"
    assert "reference-version" not in entries[0]


def test_detect_new_versions_writes_nothing_when_no_new_versions(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["25.2.4"])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path)

    assert matrix_path.read_text() == "matrix=[]\n"


def test_detect_new_versions_excludes_prereleases(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["24.1.1"])
    available = ["24.1.1", "25.2.4", "25.3.0rc1", "26.0.0"]
    mocker.patch.object(MODULE, "_fetch_versions", return_value=available)

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path)

    entries = _read_matrix(matrix_path)
    assert [entry["version"] for entry in entries] == ["25.2.4", "26.0.0"]


def test_detect_new_versions_skips_versions_with_open_pull_request(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["23.1.3"])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)
    has_pull_request = mocker.patch.object(
        MODULE,
        "_has_open_pull_request",
        side_effect=lambda branch: branch == "bot/draft-fmriprep-24.1.1",
    )

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path, "bot/draft-")

    entries = _read_matrix(matrix_path)
    assert [entry["version"] for entry in entries] == ["25.2.4"]
    assert [call.args[0] for call in has_pull_request.call_args_list] == [
        "bot/draft-fmriprep-24.1.1",
        "bot/draft-fmriprep-25.2.4",
    ]


def test_detect_new_versions_does_not_check_pull_requests_without_prefix(
    mocker, tmp_path
):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["24.1.1"])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)
    has_pull_request = mocker.patch.object(MODULE, "_has_open_pull_request")

    MODULE.detect_new_versions(config_path, tmp_path / "matrix.txt")

    has_pull_request.assert_not_called()


def test_has_open_pull_request(mocker):
    run = mocker.patch.object(MODULE.subprocess, "run")
    run.return_value.stdout = '[{"number": 12}]'

    assert MODULE._has_open_pull_request("bot/draft-fmriprep-25.2.4")
    assert run.call_args.args[0] == [
        "gh",
        "pr",
        "list",
        "--head",
        "bot/draft-fmriprep-25.2.4",
        "--state",
        "open",
        "--json",
        "number",
    ]

    run.return_value.stdout = "[]"
    assert not MODULE._has_open_pull_request("bot/draft-fmriprep-25.2.4")


def test_detect_new_versions_skips_versions_with_config_dir(mocker, tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    _write_pipeline_info(config_path, ["23.1.3"])
    mocker.patch.object(MODULE, "_fetch_versions", return_value=AVAILABLE_VERSIONS)
    has_pull_request = mocker.patch.object(
        MODULE, "_has_open_pull_request", return_value=False
    )
    pipelines_dir = tmp_path / "pipelines"
    (pipelines_dir / "processing" / "fmriprep-24.1.1").mkdir(parents=True)

    matrix_path = tmp_path / "matrix.txt"
    MODULE.detect_new_versions(config_path, matrix_path, "bot/draft-", pipelines_dir)

    entries = _read_matrix(matrix_path)
    assert [entry["version"] for entry in entries] == ["25.2.4"]
    # the pull request check is skipped for versions that already have a directory
    has_pull_request.assert_called_once_with("bot/draft-fmriprep-25.2.4")


def test_detect_new_versions_requires_pipeline_type(tmp_path):
    config_path = tmp_path / ".pipeline_info.yml"
    pipeline = {key: value for key, value in PIPELINE.items() if key != "pipeline-type"}
    pipeline["existing-versions"] = ["24.1.1"]
    config_path.write_text(yaml.safe_dump({"pipelines": [pipeline]}))

    with pytest.raises(ValueError, match="pipeline-type"):
        MODULE.detect_new_versions(config_path, tmp_path / "matrix.txt")


def test_warn_in_github_actions(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    MODULE._warn("Skipping a: 100% done\nsecond line.")

    assert (
        capsys.readouterr().out == "::warning::Skipping a: 100%25 done%0Asecond line.\n"
    )


def test_warn_outside_github_actions(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    MODULE._warn("Skipping a.")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Warning: Skipping a.\n"
