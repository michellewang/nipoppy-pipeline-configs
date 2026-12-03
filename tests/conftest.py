"""Global variables and fixtures for tests."""

import itertools
from collections.abc import Iterable
from pathlib import Path

import pytest
import pytest_mock
from nipoppy.env import PipelineTypeEnum
from nipoppy.layout import DatasetLayout
from nipoppy.tabular.manifest import Manifest
from nipoppy.workflows.dataset_init import InitWorkflow

DPATH_TESTS = Path(__file__).parent
DPATH_PIPELINES = DPATH_TESTS.parent / "pipelines"
FPATH_CONFIG = DPATH_TESTS / "data" / "global_config.json"

PIPELINE_INFO_BY_TYPE: dict[PipelineTypeEnum, Iterable[tuple[str, str, str]]] = {
    PipelineTypeEnum.BIDSIFICATION: (
        ("heudiconv", "0.12.2", "prepare"),
        ("heudiconv", "0.12.2", "convert"),
        ("heudiconv", "1.3.4", "prepare"),
        ("heudiconv", "1.3.4", "convert"),
        ("dcm2bids", "3.1.0", "prepare"),
        ("dcm2bids", "3.1.0", "convert"),
        ("dcm2bids", "3.2.0", "prepare"),
        ("dcm2bids", "3.2.0", "convert"),
        ("bidscoin", "4.3.2", "prepare"),
        ("bidscoin", "4.3.2", "edit"),
        ("bidscoin", "4.3.2", "convert"),
    ),
    PipelineTypeEnum.PROCESSING: (
        ("bids-validator", "2.0.3", "default"),  # no tracker
        ("deepprep", "25.1.0", "default"),
        ("dmri-freewater", "2.0.0", "default"),
        ("fmriprep", "20.2.7", "default"),
        ("fmriprep", "23.1.3", "default"),
        ("fmriprep", "24.1.1", "default"),
        ("fmriprep", "25.2.5", "default"),
        ("freesurfer", "7.3.2", "default"),  # tracker only
        ("freesurfer", "6.0.1", "default"),  # tracker only
        ("mriqc", "23.1.0", "default"),
        ("mriqc", "24.0.2", "default"),
        ("petprep", "0.0.10", "default"),
        ("qsiprep", "0.23.0", "default"),
        ("qsiprep", "1.0.1", "default"),
        ("qsiprep", "1.0.2", "default"),
        ("qsiprep", "1.1.1", "default"),
        ("qsiprep", "26.0.0", "default"),
        ("qsirecon", "1.1.1", "dsi_studio_autotrack"),
        ("qsirecon", "1.1.1", "mrtrix_multishell_msmt_ACT-hsvs"),
        ("xcp_d", "26.1.1", "default"),
    ),
    PipelineTypeEnum.EXTRACTION: (
        ("fs_stats", "0.2.1", "default"),
        ("fs_stats", "0.3.0", "default"),
        ("static_FC", "0.1.0", "default"),
    ),
}

PIPELINE_INFO_AND_TYPE: list[tuple[tuple[str, str, str], PipelineTypeEnum]] = (
    itertools.chain.from_iterable(
        [(pipeline_info, pipeline_type) for pipeline_info in pipeline_infos]
        for pipeline_type, pipeline_infos in PIPELINE_INFO_BY_TYPE.items()
    )
)


@pytest.fixture()
def single_subject_dataset(
    tmp_path: Path, mocker: pytest_mock.MockerFixture
) -> DatasetLayout:
    """Create dummy dataset with pipelines installed."""
    dataset_root = tmp_path / "my_dataset"
    participant_id = "01"
    session_id = "01"
    container_command = "apptainer"

    # create dataset structure
    workflow = InitWorkflow(dpath_root=dataset_root)
    workflow.run()
    layout = workflow.study.layout

    # create manifest and curation status files
    manifest = Manifest().add_or_update_records(
        {
            Manifest.col_participant_id: participant_id,
            Manifest.col_visit_id: session_id,
            Manifest.col_session_id: session_id,
            Manifest.col_datatype: None,
        }
    )
    manifest.save_with_backup(layout.fpath_manifest)

    # patch so that the test runs even if the command is not available
    mocker.patch(
        "nipoppy.container.shutil.which",
        return_value=container_command,
    )

    return layout, participant_id, session_id
