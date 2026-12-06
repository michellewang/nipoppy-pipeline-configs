"""Global variables and fixtures for tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest
import pytest_mock
import yaml
from nipoppy.config.pipeline import ProcessingPipelineConfig
from nipoppy.layout import DatasetLayout
from nipoppy.tabular.manifest import Manifest
from nipoppy.utils.utils import load_json
from nipoppy.workflows.dataset_init import InitWorkflow

DPATH_ROOT = Path(__file__).resolve().parents[2]
DPATH_PROCESSING = DPATH_ROOT / "pipelines" / "processing"
FPATH_SETUP = DPATH_ROOT / ".nipoppy-pipeline-tools" / "setup.yml"


def processing_steps() -> Iterator[tuple[Path, str, str, str]]:
    """Yield the directory, name, version and step name of each processing step."""
    for fpath_config in sorted(DPATH_PROCESSING.glob("*/config.json")):
        config = ProcessingPipelineConfig(**load_json(fpath_config, allow_json5=True))
        for step in config.STEPS:
            yield fpath_config.parent, config.NAME, config.VERSION, step.NAME


def pipeline_variables(pipeline_name: str) -> dict[str, str]:
    """Return the variables that setup.yml sets for ``pipeline_name``."""
    setup = yaml.safe_load(FPATH_SETUP.read_text())
    pipeline = (setup.get("pipelines") or {}).get(pipeline_name) or {}
    return {key: str(value) for key, value in (pipeline.get("variables") or {}).items()}


@pytest.fixture()
def single_subject_dataset(
    tmp_path: Path, mocker: pytest_mock.MockerFixture
) -> tuple[DatasetLayout, str, str]:
    """Create a study with one participant and session."""
    dataset_root = tmp_path / "my_dataset"
    participant_id = "01"
    session_id = "01"

    workflow = InitWorkflow(dpath_root=dataset_root)
    workflow.run()
    layout = workflow.study.layout

    manifest = Manifest().add_or_update_records(
        {
            Manifest.col_participant_id: participant_id,
            Manifest.col_visit_id: session_id,
            Manifest.col_session_id: session_id,
            Manifest.col_datatype: None,
        }
    )
    manifest.save_with_backup(layout.fpath_manifest)

    # The tracker doesn't run the container, so it needn't be installed.
    mocker.patch("nipoppy.container.shutil.which", return_value="apptainer")

    return layout, participant_id, session_id
