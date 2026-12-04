"""Test the script that records a pipeline version in the pipeline info file."""

import importlib.util
from pathlib import Path

import pytest

DPATH_ROOT = Path(__file__).resolve().parents[1]

PIPELINE_INFO = """\
pipelines:
  - name: fmriprep
    pipeline-type: processing
    existing-versions:
      - 23.1.3
      - 24.1.1
  - name: mriqc
    pipeline-type: processing
    existing-versions:
      - 23.1.0
"""


def _load_module():
    fpath_script = DPATH_ROOT / "scripts" / "update_pipeline_info.py"
    spec = importlib.util.spec_from_file_location("update_pipeline_info", fpath_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_module()


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / ".pipeline_info.yml"
    path.write_text(PIPELINE_INFO)
    return path


def test_update_pipeline_info_appends_one_line(config_path):
    MODULE.update_pipeline_info(config_path, "fmriprep", "25.2.4")

    assert config_path.read_text() == PIPELINE_INFO.replace(
        "      - 24.1.1\n", "      - 24.1.1\n      - 25.2.4\n"
    )


def test_update_pipeline_info_keeps_repository_file_unchanged(tmp_path):
    # the real file must round-trip, so the PR only shows the added line
    text = (DPATH_ROOT / ".pipeline_info.yml").read_text()
    config_path = tmp_path / ".pipeline_info.yml"
    config_path.write_text(text)
    version = MODULE.yaml.safe_load(text)["pipelines"][0]["existing-versions"][-1]

    MODULE.update_pipeline_info(config_path, "fmriprep", version)

    assert config_path.read_text() == text


def test_update_pipeline_info_already_listed(config_path):
    MODULE.update_pipeline_info(config_path, "fmriprep", "24.1.1")

    assert config_path.read_text() == PIPELINE_INFO


def test_update_pipeline_info_keeps_versions_as_strings(config_path):
    MODULE.update_pipeline_info(config_path, "mriqc", "24.0")

    data = MODULE.yaml.safe_load(config_path.read_text())
    assert data["pipelines"][1]["existing-versions"] == ["23.1.0", "24.0"]


def test_update_pipeline_info_unknown_pipeline(config_path):
    with pytest.raises(ValueError, match="'qsiprep' not found"):
        MODULE.update_pipeline_info(config_path, "qsiprep", "1.0.0")
