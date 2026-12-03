"""Test the tracker configs of the processing pipelines.

nipoppy-pipeline-tools checks everything else; it doesn't run the trackers.
"""

import warnings
from pathlib import Path

import pytest
from conftest import pipeline_variables, processing_steps
from nipoppy.config.main import Config
from nipoppy.env import PipelineTypeEnum
from nipoppy.layout import DatasetLayout
from nipoppy.workflows.pipeline_store.install import PipelineInstallWorkflow
from nipoppy.workflows.tracker import PipelineTracker


@pytest.mark.parametrize(
    "dpath_pipeline,pipeline_name,pipeline_version,pipeline_step",
    processing_steps(),
)
def test_tracker(
    dpath_pipeline: Path,
    pipeline_name: str,
    pipeline_version: str,
    pipeline_step: str,
    single_subject_dataset,
):
    """Track one participant and check that every placeholder is replaced."""
    layout, participant_id, session_id = single_subject_dataset
    layout: DatasetLayout

    PipelineInstallWorkflow(
        dpath_root=layout.dpath_root, source=dpath_pipeline, skip_container=True
    ).run()
    config = Config.load(layout.fpath_config)
    config.PIPELINE_VARIABLES.set_variables(
        PipelineTypeEnum.PROCESSING,
        pipeline_name,
        pipeline_version,
        pipeline_variables(pipeline_name),
    )
    config.save(layout.fpath_config)

    tracker = PipelineTracker(
        dpath_root=layout.dpath_root,
        pipeline_name=pipeline_name,
        pipeline_version=pipeline_version,
        pipeline_step=pipeline_step,
    )
    if tracker.pipeline_step_config.TRACKER_CONFIG_FILE is None:
        pytest.xfail(f"{pipeline_name} {pipeline_version} has no tracker config file")

    # Nipoppy warns about placeholders it can't replace.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        tracker.run_single(participant_id=participant_id, session_id=session_id)
