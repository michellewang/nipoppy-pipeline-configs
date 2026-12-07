"""Test the LLM-based pipeline config curation script."""

import dataclasses
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

DPATH_ROOT = Path(__file__).resolve().parents[2]


def _load_update_config_module():
    fpath_script = DPATH_ROOT / "scripts" / "update_config_with_llm.py"
    spec = importlib.util.spec_from_file_location(
        "update_config_with_llm", fpath_script
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_update_config_module()

_build_context = MODULE._build_context


class FakePipelineTools:
    """Stands in for the nipoppy-pipeline-tools command.

    Each check writes the next of ``reports`` (lists of findings), or a clean
    report once they run out. ``calls`` holds the command lines.
    """

    def __init__(self):
        self.reports = []
        self.command_diff = {}
        self.returncode = None
        self.calls = []

    def run(self, args, **kwargs):
        """Record ``args`` and write the next report to the ``--report`` path."""
        self.calls.append(args)
        if self.returncode is not None:
            return subprocess.CompletedProcess(args, self.returncode, "", "boom\n")
        findings = self.reports.pop(0) if self.reports else []
        report = {
            "pipelines": [
                {
                    "tiers": {
                        "simulation": {
                            "findings": findings,
                            "extras": {"command_diff": self.command_diff},
                        }
                    }
                }
            ]
        }
        report_path = Path(args[args.index("--report") + 1])
        report_path.write_text(json.dumps(report))
        return subprocess.CompletedProcess(args, 1 if findings else 0, "", "")


def _finding(check_id, message, file=None, severity="error", blocking=True):
    return {
        "check_id": check_id,
        "message": message,
        "file": file,
        "severity": severity,
        "blocking": blocking,
    }


CANNED_INVOCATION_SCHEMA = {
    "type": "object",
    "required": ["foo", "bar"],
    "properties": {"foo": {"type": "string"}, "bar": {"type": "string"}},
}


class FakeInvocationSchema:
    """Stands in for ``bosh invocation <descriptor> -w``.

    Writes ``schema`` into the descriptor under "invocation-schema", or
    ``written_text`` instead of the descriptor if it is set. ``calls`` holds
    the command lines.
    """

    def __init__(self):
        self.schema = CANNED_INVOCATION_SCHEMA
        self.written_text = None
        self.stderr = ""
        self.returncode = 0
        self.calls = []

    def run(self, args, **kwargs):
        """Record ``args`` and write the schema into the descriptor."""
        self.calls.append(args)
        if self.returncode == 0:
            descriptor_path = Path(args[2])
            if self.written_text is not None:
                descriptor_path.write_text(self.written_text)
            elif self.schema is not None:
                descriptor = json.loads(descriptor_path.read_text())
                descriptor["invocation-schema"] = self.schema
                descriptor_path.write_text(json.dumps(descriptor))
        return subprocess.CompletedProcess(args, self.returncode, "", self.stderr)


@pytest.fixture(autouse=True)
def invocation_schema() -> FakeInvocationSchema:
    return FakeInvocationSchema()


@pytest.fixture(autouse=True)
def pipeline_tools(monkeypatch, invocation_schema) -> FakePipelineTools:
    fake = FakePipelineTools()
    run = subprocess.run

    def fake_run(args, **kwargs):
        if args[0] == "fake-pipeline-tools":
            return fake.run(args, **kwargs)
        if args[:2] == ["bosh", "invocation"] and "-w" in args:
            return invocation_schema.run(args, **kwargs)
        return run(args, **kwargs)

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)
    monkeypatch.setattr(
        MODULE, "_pipeline_tools_executable", lambda: "fake-pipeline-tools"
    )
    return fake


def _write_config(config_dir, data):
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.json"
    config_path.write_text(json.dumps(data, indent=4) + "\n")


def _write_referenced_files(config_dir, filenames):
    for filename in filenames:
        (config_dir / filename).write_text("{}\n")


def _write_processing_pipeline(config_dir, name, version, variables=None, ext=".json5"):
    """Write a one-step processing config whose step files have extension ``ext``.

    Reference versions use ``.json`` and new versions use ``.json5``.
    """
    steps = [
        {
            "INVOCATION_FILE": f"invocation{ext}",
            "DESCRIPTOR_FILE": "descriptor.json",
            "HPC_CONFIG_FILE": f"hpc{ext}",
            "TRACKER_CONFIG_FILE": f"tracker{ext}",
        }
    ]
    _write_config(
        config_dir,
        {
            "NAME": name,
            "VERSION": version,
            "STEPS": steps,
            "VARIABLES": variables or {},
            "PIPELINE_TYPE": "processing",
            "SCHEMA_VERSION": "1.0",
        },
    )
    _write_referenced_files(
        config_dir,
        [f"invocation{ext}", "descriptor.json", f"hpc{ext}", f"tracker{ext}"],
    )


def _write_bidscoin_pipeline(config_dir, name, version):
    steps = [
        {
            "NAME": "prepare",
            "INVOCATION_FILE": "invocation-[[STEP_NAME]].json",
            "DESCRIPTOR_FILE": "descriptor-bidsmapper.json",
        },
        {
            "NAME": "edit",
            "INVOCATION_FILE": "invocation-[[STEP_NAME]].json",
            "DESCRIPTOR_FILE": "descriptor-bidseditor.json",
        },
        {
            "NAME": "convert",
            "INVOCATION_FILE": "invocation-[[STEP_NAME]].json",
            "DESCRIPTOR_FILE": "descriptor-bidscoiner.json",
        },
    ]
    _write_config(
        config_dir,
        {
            "NAME": name,
            "VERSION": version,
            "STEPS": steps,
            "PIPELINE_TYPE": "bidsification",
            "SCHEMA_VERSION": "1.0",
        },
    )
    _write_referenced_files(
        config_dir,
        [
            "invocation-prepare.json",
            "invocation-edit.json",
            "invocation-convert.json",
            "descriptor-bidsmapper.json",
            "descriptor-bidseditor.json",
            "descriptor-bidscoiner.json",
        ],
    )


VALID_INVOCATION = {"foo": "a", "bar": "b"}

VALID_TRACKER = {
    "PATHS": ["anat/[[NIPOPPY_BIDS_PARTICIPANT_ID]]_desc-preproc_T1w.json"],
    "PARTICIPANT_SESSION_DIR": (
        "[[NIPOPPY_BIDS_PARTICIPANT_ID]]/[[NIPOPPY_BIDS_SESSION_ID]]"
    ),
    "SCHEMA_VERSION": "1.0",
}

VALID_CONFIG = {
    "NAME": "fmriprep",
    "VERSION": "25.3.0",
    "STEPS": [
        {
            "INVOCATION_FILE": "invocation.json5",
            "DESCRIPTOR_FILE": "descriptor.json",
            "HPC_CONFIG_FILE": "hpc.json5",
            "TRACKER_CONFIG_FILE": "tracker.json5",
        }
    ],
    "VARIABLES": {"FREESURFER_LICENSE_FILE": "Path to FreeSurfer license file"},
    "PIPELINE_TYPE": "processing",
    "SCHEMA_VERSION": "1.0",
}

CANNED_SUBSTITUTIONS = {
    "substitutions_doc_url": "https://example.com/ref",
    "sections": {
        "common-substitutions": [
            "[[NIPOPPY_DPATH_ROOT]]: root directory",
            "[[NIPOPPY_DPATH_BIDS]]: bids directory",
        ],
        "pipeline-configuration-files": ["[[PIPELINE_NAME]]: pipeline name"],
        "bidsification-pipeline-invocation-files": [
            "[[NIPOPPY_PARTICIPANT_ID]]: participant id"
        ],
        "processing-pipeline-invocation-files": [
            "[[NIPOPPY_DPATH_PIPELINE_OUTPUT]]: output directory",
            "[[NIPOPPY_PARTICIPANT_ID]]: participant id",
        ],
        "extraction-pipeline-invocation-files": [
            "[[NIPOPPY_DPATH_PIPELINE_IDP]]: idp directory"
        ],
        "tracker-configuration-files": ["[[NIPOPPY_SESSION_ID]]: session id"],
    },
}


def _write_valid_descriptor(config_dir):
    descriptor = {
        "name": "test-pipeline",
        "tool-version": "1.0.0",
        "description": "test",
        "author": "test",
        "command-line": "test --foo [FOO] --bar [BAR]",
        "schema-version": "0.5",
        "inputs": [
            {
                "id": "foo",
                "name": "Foo",
                "type": "String",
                "value-key": "[FOO]",
                "command-line-flag": "--foo",
                "optional": False,
            },
            {
                "id": "bar",
                "name": "Bar",
                "type": "String",
                "value-key": "[BAR]",
                "command-line-flag": "--bar",
                "optional": False,
            },
        ],
    }
    (config_dir / "descriptor.json").write_text(json.dumps(descriptor, indent=2) + "\n")


def _write_valid_files(config_dir, ext=".json5"):
    _write_valid_descriptor(config_dir)
    (config_dir / f"invocation{ext}").write_text(
        json.dumps(VALID_INVOCATION, indent=1) + "\n"
    )
    (config_dir / f"hpc{ext}").write_text("{}\n")
    (config_dir / f"tracker{ext}").write_text(
        json.dumps(VALID_TRACKER, indent=1) + "\n"
    )


def _make_processing_pipeline(root, version, variables=None, ext=".json5"):
    config_dir = root / f"fmriprep-{version}"
    _write_processing_pipeline(
        config_dir, "fmriprep", version, variables=variables, ext=ext
    )
    _write_valid_files(config_dir, ext=ext)
    return config_dir


def _make_processing_pipeline_with_reference(
    root, version="25.3.0", ref_version="25.2.4", variables=None
):
    _make_processing_pipeline(root, ref_version, variables=variables, ext=".json")
    return _make_processing_pipeline(root, version, variables=variables)


def _make_diff_summary(context, cli="", output_files=""):
    summary = MODULE.LazyDiffSummary(None, context, max_retries=0)
    summary._cli = cli
    summary._output_files = output_files
    return summary


def _set_empty_diff_summary(context):
    context.diff_summary = _make_diff_summary(context)
    return context


def test_build_context_with_reference_dir(tmp_path: Path):
    root = tmp_path / "pipelines" / "processing"
    # The reference does not need to sit next to the new config.
    reference_dir = tmp_path / "elsewhere" / "previous-config"
    new_dir = root / "fmriprep-25.3.0"
    variables = {"FREESURFER_LICENSE_FILE": "Path to FreeSurfer license file"}
    _write_processing_pipeline(
        reference_dir, "fmriprep", "25.2.4", variables=variables, ext=".json"
    )
    _write_processing_pipeline(new_dir, "fmriprep", "25.3.0", variables=variables)
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    context = _build_context(
        new_dir,
        reference_dir=reference_dir,
        diff_path=diff_path,
    )

    assert context.pipeline_name == "fmriprep"
    assert context.pipeline_version == "25.3.0"
    assert context.pipeline_type == "processing"
    assert context.new_config_dir == new_dir
    assert context.new_variables == variables
    assert context.reference_config_dir == reference_dir
    assert context.reference_version == "25.2.4"
    assert context.diff == "- add --new-flag\n"
    assert context.starting_config == json.loads((new_dir / "config.json").read_text())
    expected_keys = {
        "default:INVOCATION_FILE",
        "default:HPC_CONFIG_FILE",
        "default:TRACKER_CONFIG_FILE",
    }
    assert set(context.new_files) == expected_keys
    assert set(context.reference_files) == expected_keys
    entry = context.new_files["default:INVOCATION_FILE"]
    assert entry.role == "INVOCATION_FILE"
    assert entry.path == new_dir / "invocation.json5"
    assert entry.step_name == "default"
    reference_entry = context.reference_files["default:INVOCATION_FILE"]
    assert reference_entry.path == reference_dir / "invocation.json"


def test_build_context_step_name_templates(tmp_path: Path):
    root = tmp_path / "pipelines" / "bidsification"
    reference_dir = root / "bidscoin-4.2.0"
    _write_bidscoin_pipeline(reference_dir, "bidscoin", "4.2.0")
    config_dir = root / "bidscoin-5.0.0"
    _write_bidscoin_pipeline(config_dir, "bidscoin", "5.0.0")

    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("bidscoin-4.2.0")
    )

    expected_keys = {
        "prepare:INVOCATION_FILE",
        "edit:INVOCATION_FILE",
        "convert:INVOCATION_FILE",
    }
    assert set(context.new_files) == expected_keys
    entry = context.new_files["convert:INVOCATION_FILE"]
    assert entry.path == config_dir / "invocation-convert.json"
    assert entry.step_name == "convert"


def test_build_context_reference_missing_raises(tmp_path: Path):
    config_dir = tmp_path / "fmriprep-25.3.0"
    _write_processing_pipeline(config_dir, "fmriprep", "25.3.0")

    with pytest.raises(FileNotFoundError):
        _build_context(
            config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
        )


def test_build_context_missing_config_json_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        _build_context(
            tmp_path / "fmriprep-25.3.0", reference_dir=tmp_path / "fmriprep-25.2.4"
        )


def test_build_context_includes_declared_files_missing_on_disk(tmp_path: Path):
    _write_processing_pipeline(
        tmp_path / "fmriprep-25.2.4", "fmriprep", "25.2.4", ext=".json"
    )
    config_dir = tmp_path / "fmriprep-25.3.0"
    _write_config(
        config_dir,
        {
            "NAME": "fmriprep",
            "VERSION": "25.3.0",
            "PIPELINE_TYPE": "processing",
            "STEPS": [
                {
                    "INVOCATION_FILE": "invocation.json",
                    "DESCRIPTOR_FILE": "descriptor.json",
                    "HPC_CONFIG_FILE": "hpc.json",
                }
            ],
        },
    )
    (config_dir / "descriptor.json").write_text("{}\n")

    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )

    expected_keys = {
        "default:INVOCATION_FILE",
        "default:HPC_CONFIG_FILE",
    }
    assert set(context.new_files) == expected_keys
    assert context.pipeline_type == "processing"
    assert not context.new_files["default:INVOCATION_FILE"].path.is_file()


def test_build_context_includes_unresolved_template_names(tmp_path: Path):
    _write_config(
        tmp_path / "pipeline-0.9.0",
        {
            "NAME": "pipeline",
            "VERSION": "0.9.0",
            "PIPELINE_TYPE": "processing",
            "STEPS": [
                {
                    "INVOCATION_FILE": "invocation-[[STEP_NAME]].json",
                    "DESCRIPTOR_FILE": "descriptor-[[STEP_NAME]].json",
                }
            ],
        },
    )
    (tmp_path / "pipeline-0.9.0" / "descriptor-[[STEP_NAME]].json").write_text("{}\n")
    config_dir = tmp_path / "pipeline-1.0.0"
    _write_config(
        config_dir,
        {
            "NAME": "pipeline",
            "VERSION": "1.0.0",
            "PIPELINE_TYPE": "processing",
            "STEPS": [
                {
                    "INVOCATION_FILE": "invocation-[[STEP_NAME]].json",
                    "DESCRIPTOR_FILE": "descriptor-[[STEP_NAME]].json",
                }
            ],
        },
    )
    (config_dir / "descriptor-[[STEP_NAME]].json").write_text("{}\n")

    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("pipeline-0.9.0")
    )

    expected_keys = {
        "default:INVOCATION_FILE",
    }
    assert set(context.new_files) == expected_keys
    assert "[[STEP_NAME]]" in str(context.new_files["default:INVOCATION_FILE"].path)


def test_build_context_missing_diff_file(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)

    with pytest.raises(FileNotFoundError):
        _build_context(
            config_dir,
            reference_dir=config_dir.with_name("fmriprep-25.2.4"),
            diff_path=tmp_path / "missing.txt",
        )


def test_read_substitutions_reference_committed_file():
    reference = MODULE._read_substitutions_reference()
    expected_sections = set(
        MODULE.SUBSTITUTIONS_SECTIONS_BY_ROLE["TRACKER_CONFIG_FILE"]
    )
    expected_sections.update(MODULE.PIPELINE_TYPE_SUBSTITUTIONS_SECTIONS.values())
    assert set(reference["sections"]) >= expected_sections
    assert reference["substitutions_doc_url"]


def test_read_substitutions_reference_missing_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        MODULE._read_substitutions_reference(tmp_path / "missing.json")


def _context_with_substitutions(tmp_path):
    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.substitutions = CANNED_SUBSTITUTIONS
    return context


def test_substitutions_section_none_when_not_loaded(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    context.substitutions = None
    assert MODULE._substitutions_section(context, "INVOCATION_FILE") is None


def test_substitutions_section_includes_common_and_pipeline_sections(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    text = MODULE._substitutions_section(context, "CONFIG_FILE")
    assert text.startswith("Available Nipoppy substitutions:")
    assert "- [[NIPOPPY_DPATH_ROOT]]: root directory" in text
    assert "- [[PIPELINE_NAME]]: pipeline name" in text
    assert "[[NIPOPPY_SESSION_ID]]" not in text


def test_substitutions_section_processing_invocation(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    text = MODULE._substitutions_section(context, "INVOCATION_FILE")
    assert "- [[NIPOPPY_DPATH_PIPELINE_OUTPUT]]: output directory" in text
    assert "[[NIPOPPY_DPATH_PIPELINE_IDP]]" not in text
    assert "[[NIPOPPY_PARTICIPANT_ID]]: participant id" in text


def test_substitutions_section_bidsification_invocation(tmp_path: Path):
    root = tmp_path / "pipelines" / "bidsification"
    _write_bidscoin_pipeline(root / "bidscoin-4.2.0", "bidscoin", "4.2.0")
    config_dir = root / "bidscoin-5.0.0"
    _write_bidscoin_pipeline(config_dir, "bidscoin", "5.0.0")
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("bidscoin-4.2.0")
    )
    context.substitutions = CANNED_SUBSTITUTIONS
    text = MODULE._substitutions_section(context, "INVOCATION_FILE")
    assert "- [[NIPOPPY_PARTICIPANT_ID]]: participant id" in text
    assert "[[NIPOPPY_DPATH_PIPELINE_OUTPUT]]" not in text
    assert "[[NIPOPPY_DPATH_PIPELINE_IDP]]" not in text


def test_substitutions_section_tracker(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    text = MODULE._substitutions_section(context, "TRACKER_CONFIG_FILE")
    assert "- [[NIPOPPY_SESSION_ID]]: session id" in text
    assert "[[NIPOPPY_DPATH_PIPELINE_OUTPUT]]" not in text


def test_substitutions_section_missing_section_raises(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    context.substitutions = {
        "substitutions_doc_url": "https://example.com",
        "sections": {"common-substitutions": ["- [[TOKEN]]: x"]},
    }
    with pytest.raises(ValueError, match="pipeline-configuration-files"):
        MODULE._substitutions_section(context, "INVOCATION_FILE")


def test_curation_prompt_includes_substitutions(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    _set_empty_diff_summary(context)
    entry = context.new_files["default:INVOCATION_FILE"]
    prompt = MODULE._build_curation_prompt(context, entry)
    assert "Available Nipoppy substitutions:\n" in prompt
    assert "- [[NIPOPPY_DPATH_PIPELINE_OUTPUT]]: output directory" in prompt


INVOCATION_SCHEMA_HEADER = "Here is the JSON Schema that the invocation must satisfy:\n"


def test_curation_prompt_includes_invocation_schema(tmp_path: Path, invocation_schema):
    context = _context_with_substitutions(tmp_path)
    _set_empty_diff_summary(context)
    entry = context.new_files["default:INVOCATION_FILE"]
    prompt = MODULE._build_curation_prompt(context, entry)
    schema_text = json.dumps(CANNED_INVOCATION_SCHEMA, indent=2)
    assert INVOCATION_SCHEMA_HEADER + schema_text in prompt
    # after the role guidance, before the reference file
    schema_index = prompt.index(INVOCATION_SCHEMA_HEADER)
    assert prompt.index(MODULE.ROLE_GUIDANCE["INVOCATION_FILE"]) < schema_index
    assert schema_index < prompt.index("reference file from a previous version")
    # bosh writes into a copy, never into the descriptor itself
    ((_, _, copy_path, _),) = invocation_schema.calls
    assert copy_path != str(entry.descriptor_path)
    assert Path(copy_path).name == entry.descriptor_path.name
    assert "invocation-schema" not in entry.descriptor_path.read_text()


@pytest.mark.parametrize("role", ["TRACKER_CONFIG_FILE", "HPC_CONFIG_FILE"])
def test_curation_prompt_other_roles_exclude_invocation_schema(
    tmp_path: Path, invocation_schema, role
):
    context = _context_with_substitutions(tmp_path)
    _set_empty_diff_summary(context)
    prompt = MODULE._build_curation_prompt(
        context, context.new_files[f"default:{role}"]
    )
    assert INVOCATION_SCHEMA_HEADER not in prompt
    assert invocation_schema.calls == []


def test_curation_prompt_invocation_without_descriptor_raises(tmp_path: Path):
    context = _context_with_substitutions(tmp_path)
    _set_empty_diff_summary(context)
    entry = dataclasses.replace(
        context.new_files["default:INVOCATION_FILE"], descriptor_path=None
    )
    with pytest.raises(ValueError, match="no descriptor"):
        MODULE._build_curation_prompt(context, entry)


def test_invocation_schema_generated_once_per_descriptor(
    tmp_path: Path, invocation_schema
):
    context = _context_with_substitutions(tmp_path)
    _set_empty_diff_summary(context)
    entry = context.new_files["default:INVOCATION_FILE"]
    first = MODULE._build_curation_prompt(context, entry)
    second = MODULE._build_curation_prompt(context, entry)
    assert first == second
    assert len(invocation_schema.calls) == 1


def test_invocation_schema_nonzero_exit_raises(tmp_path: Path, invocation_schema):
    _write_valid_descriptor(tmp_path)
    invocation_schema.returncode = 2
    invocation_schema.stderr = "Invalid descriptor.\n"
    with pytest.raises(RuntimeError, match="exited with code 2:\nInvalid descriptor"):
        MODULE._invocation_schema(tmp_path / "descriptor.json")


@pytest.mark.parametrize("written_text", ["not json", '{"name": "test"}'])
def test_invocation_schema_not_written_raises(
    tmp_path: Path, invocation_schema, written_text
):
    _write_valid_descriptor(tmp_path)
    invocation_schema.written_text = written_text
    with pytest.raises(RuntimeError, match="did not write an 'invocation-schema'"):
        MODULE._invocation_schema(tmp_path / "descriptor.json")


def test_invocation_schema_bosh_missing_raises(tmp_path: Path, monkeypatch):
    _write_valid_descriptor(tmp_path)

    def fake_run(args, **kwargs):
        raise FileNotFoundError(args[0])

    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="bosh is not installed"):
        MODULE._invocation_schema(tmp_path / "descriptor.json")


def test_invocation_schema_with_installed_bosh(tmp_path: Path, monkeypatch):
    # the real bosh: boutiques and boutiques_next both list the inputs
    monkeypatch.setattr(MODULE.subprocess, "run", subprocess.run)
    _write_valid_descriptor(tmp_path)
    descriptor_text = (tmp_path / "descriptor.json").read_text()
    schema = json.loads(MODULE._invocation_schema(tmp_path / "descriptor.json"))
    assert set(schema["properties"]) == {"foo", "bar"}
    assert (tmp_path / "descriptor.json").read_text() == descriptor_text


def test_curate_config_files_retry_prompt_includes_invocation_schema(
    tmp_path: Path, monkeypatch, invocation_schema
):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    invocation_prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        if "INVOCATION_FILE" in user_prompt:
            invocation_prompts.append(user_prompt)
            if len(invocation_prompts) == 1:
                return "not json"
            return json.dumps(VALID_INVOCATION)
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        return "{}"

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=1)

    assert len(invocation_prompts) == 2
    retry_prompt = invocation_prompts[1]
    assert "previous attempt was not valid" in retry_prompt
    assert INVOCATION_SCHEMA_HEADER in retry_prompt
    assert len(invocation_schema.calls) == 1


def test_parser_accepts_substitutions_reference(tmp_path: Path):
    parser = MODULE._build_parser()
    args = parser.parse_args(
        [
            "config-dir",
            "--output-dir",
            "out",
            "--reference-dir",
            "ref",
            "--diff-file",
            "diff.txt",
            "--substitutions-reference",
            str(tmp_path / "ref.json"),
        ]
    )
    assert args.substitutions_reference == tmp_path / "ref.json"


def test_parser_requires_diff_file():
    parser = MODULE._build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            ["config-dir", "--output-dir", "out", "--reference-dir", "ref"]
        )


def test_parser_requires_output_dir():
    parser = MODULE._build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(
            ["config-dir", "--reference-dir", "ref", "--diff-file", "diff.txt"]
        )


def test_lazy_diff_summary_output_files_requires_diff(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    assert context.diff is None

    summary = MODULE.LazyDiffSummary(None, context, max_retries=2)

    assert summary.cli == "No changes"
    with pytest.raises(ValueError, match="diff file is required"):
        summary.output_files


def test_lazy_diff_summary_sections_computed_on_access(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    descriptor_path = config_dir / "descriptor.json"
    descriptor = json.loads(descriptor_path.read_text())
    descriptor["command-line"] = descriptor["command-line"] + " --new-flag"
    descriptor_path.write_text(json.dumps(descriptor) + "\n")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add traces\n")
    context = _build_context(
        config_dir,
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )
    prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        if '"cli"' in user_prompt:
            return json.dumps({"cli": "added --new-flag flag"})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": "new output file"})
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    summary = MODULE.LazyDiffSummary(llm_config, context, max_retries=2)

    assert summary.cli == "added --new-flag flag"
    assert summary.output_files == "new output file"
    assert "--new-flag" in prompts[0]
    assert '"cli"' in prompts[0]
    assert "- add traces" in prompts[1]
    assert '"output_files"' in prompts[1]


def test_parse_summary_section_returns_string():
    result = MODULE._parse_summary_section(
        json.dumps({"output_files": "new output file"}), "output_files"
    )

    assert result == "new output file"


def test_parse_summary_section_returns_issues():
    for payload in [
        "{bad json",
        json.dumps({"cli": "only one key"}),
        json.dumps({"output_files": 3}),
    ]:
        assert isinstance(MODULE._parse_summary_section(payload, "output_files"), list)


def test_lazy_diff_summary_retries_then_valid(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add traces\n")
    context = _build_context(
        config_dir,
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )
    prompts = []
    call_count = {"n": 0}

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        call_count["n"] += 1
        if call_count["n"] == 1:
            return "{bad json"
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": "added traces"})
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    summary = MODULE.LazyDiffSummary(llm_config, context, max_retries=1)

    assert summary.cli == "No changes"
    assert summary.output_files == "added traces"
    assert call_count["n"] == 2
    assert "previous attempt" in prompts[1]


def test_lazy_diff_summary_cli_no_call_when_descriptors_identical(
    tmp_path: Path, monkeypatch
):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("")
    context = _build_context(
        config_dir,
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )
    calls = []

    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        return json.dumps({"output_files": "no additions"})

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    summary = MODULE.LazyDiffSummary(llm_config, context, max_retries=0)

    assert summary.cli == "No changes"
    assert calls == []
    assert summary.output_files == "no additions"
    assert len(calls) == 1
    assert '"output_files"' in calls[0]


def test_lazy_diff_summary_gives_up_after_max_retries(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- change output\n")
    context = _build_context(
        config_dir,
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )
    call_count = {"n": 0}

    def fake_call(llm_config, system_prompt, user_prompt):
        call_count["n"] += 1
        return "{bad json"

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    summary = MODULE.LazyDiffSummary(llm_config, context, max_retries=2)

    with pytest.raises(RuntimeError, match="Failed to summarize"):
        summary.output_files

    assert call_count["n"] == 3


@pytest.mark.parametrize(
    "payload",
    [
        "{bad json",
        json.dumps({"cli": "only one key"}),
        json.dumps({"output_files": 3}),
    ],
)
def test_lazy_diff_summary_invalid_response_variants(tmp_path, monkeypatch, payload):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- change\n")
    context = _build_context(
        config_dir,
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )

    def fake_call(llm_config, system_prompt, user_prompt):
        return payload

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    summary = MODULE.LazyDiffSummary(llm_config, context, max_retries=0)

    with pytest.raises(RuntimeError, match="Failed to summarize"):
        summary.output_files


def test_validate_output_clean(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )

    assert MODULE._validate_output(context) == []


def test_validate_output_missing_file(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    (config_dir / "invocation.json5").unlink()

    with pytest.raises(FileNotFoundError):
        MODULE._validate_output(context)


def test_validate_output_invalid_json(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    (config_dir / "invocation.json5").write_text("{not json")

    issues = MODULE._validate_output(context)

    assert issues
    assert any("not valid JSON" in issue for issue in issues)


def test_validate_output_includes_pipeline_tools_errors(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.pipeline_tools = MODULE.PipelineToolsResult(
        errors=[
            MODULE.ToolFinding("static/nipoppy/invocation", "bad", "invocation.json5")
        ],
        warnings=[MODULE.ToolFinding("static/convention/x", "meh")],
    )

    assert MODULE._validate_output(context) == [
        "static/nipoppy/invocation in invocation.json5: bad"
    ]


def test_validate_output_leftover_invocation_filler(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    (config_dir / "invocation.json5").write_text(
        json.dumps({"foo": "a", "bar": "example_bar"})
    )

    issues = MODULE._validate_output(context)

    assert issues
    assert "unfilled placeholders" in issues[0]


def test_validate_output_leftover_invocation_file_filler(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    (config_dir / "invocation.json5").write_text(
        json.dumps({"foo": "a", "bar": "/path/to/file"})
    )

    issues = MODULE._validate_output(context)

    assert issues
    assert "unfilled placeholders" in issues[0]


def test_validate_output_leftover_tracker_filler(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    (config_dir / "tracker.json5").write_text(
        json.dumps(
            {
                "PATHS": ["anat/[[NIPOPPY_BIDS_PARTICIPANT_ID]]*_example.txt"],
                "PARTICIPANT_SESSION_DIR": (
                    "[[NIPOPPY_BIDS_PARTICIPANT_ID]]/" "[[NIPOPPY_BIDS_SESSION_ID]]"
                ),
                "SCHEMA_VERSION": "1.0",
            }
        )
    )

    issues = MODULE._validate_output(context)

    assert issues
    assert "example placeholders" in issues[0]


def test_curate_config_file_curates_config(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    calls = []

    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        return json.dumps(VALID_CONFIG)

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_file(llm_config, context, max_retries=0)

    assert json.loads((config_dir / "config.json").read_text()) == VALID_CONFIG
    assert "main pipeline configuration file" in calls[0]
    assert "reference file from a previous version" in calls[0]
    assert "same number of steps as the reference file" in calls[0]


def test_curate_config_file_rejects_structural_change_then_valid(
    tmp_path: Path, monkeypatch
):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    bad_config = dict(VALID_CONFIG)
    bad_config["STEPS"] = [{"INVOCATION_FILE": "other.json"}]
    calls = []
    call_count = {"n": 0}

    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        call_count["n"] += 1
        return (
            json.dumps(bad_config) if call_count["n"] == 1 else json.dumps(VALID_CONFIG)
        )

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_file(llm_config, context, max_retries=1)

    assert call_count["n"] == 2
    assert json.loads((config_dir / "config.json").read_text()) == VALID_CONFIG
    assert "previous attempt" in calls[1]
    assert "STEPS" in calls[1]


def test_validate_config_file(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )

    assert MODULE._validate_config_file(context) == []

    config_path = config_dir / "config.json"
    data = json.loads(config_path.read_text())
    data["NAME"] = "different"
    config_path.write_text(json.dumps(data))
    issues = MODULE._validate_config_file(context)
    assert any("NAME" in issue for issue in issues)

    data = json.loads(config_path.read_text())
    data["STEPS"][0]["HPC_CONFIG_FILE"] = "other-hpc.json"
    config_path.write_text(json.dumps(data))
    issues = MODULE._validate_config_file(context)
    assert any("STEPS" in issue for issue in issues)

    config_path.write_text("{bad json")
    issues = MODULE._validate_config_file(context)
    assert any("not valid JSON" in issue for issue in issues)


def _validate_modified_config(tmp_path, modify):
    """Apply ``modify`` to a valid curated config and return the validation issues."""
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    config_path = config_dir / "config.json"
    data = json.loads(config_path.read_text())
    modify(data)
    config_path.write_text(json.dumps(data))
    return MODULE._validate_config_file(context)


def test_validate_config_file_missing_steps(tmp_path: Path):
    issues = _validate_modified_config(tmp_path, lambda data: data.pop("STEPS"))
    assert any("'STEPS' is missing or has 0 elements" in issue for issue in issues)


@pytest.mark.parametrize(
    "key,file_name",
    [
        ("TRACKER_CONFIG_FILE", "sub/tracker.json5"),
        ("TRACKER_CONFIG_FILE", "../tracker.json5"),
        ("INVOCATION_FILE", "sub/invocation.json5"),
    ],
)
def test_validate_config_file_path_with_directory(tmp_path: Path, key, file_name):
    def modify(data):
        data["STEPS"][0][key] = file_name

    issues = _validate_modified_config(tmp_path, modify)
    assert (
        f"STEPS[0].{key} must be a file name without a directory, got {file_name!r}."
        in issues
    )


def test_validate_config_file_descriptor_path_with_directory(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["DESCRIPTOR_FILE"] = "../fmriprep-25.2.4/descriptor.json"

    issues = _validate_modified_config(tmp_path, modify)
    assert (
        "STEPS[0].DESCRIPTOR_FILE must be the name of one of these descriptor files: "
        "['descriptor.json'], got '../fmriprep-25.2.4/descriptor.json'." in issues
    )


def test_validate_config_file_descriptor_not_a_descriptor(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["DESCRIPTOR_FILE"] = "pybids_ignore.json"

    config_dir = tmp_path / "fmriprep-25.3.0"
    config_dir.mkdir()
    (config_dir / "pybids_ignore.json").write_text('["*.txt"]\n')

    issues = _validate_modified_config(tmp_path, modify)
    assert (
        "STEPS[0].DESCRIPTOR_FILE must be the name of one of these descriptor files: "
        "['descriptor.json'], got 'pybids_ignore.json'." in issues
    )


def test_validate_config_file_wrong_descriptor_name(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["DESCRIPTOR_FILE"] = "descriptor.json5"

    issues = _validate_modified_config(tmp_path, modify)
    assert any(
        "DESCRIPTOR_FILE must be the name of one of these descriptor files: "
        "['descriptor.json'], got 'descriptor.json5'." in issue
        and "descriptor.json" in issue
        for issue in issues
    )


def test_validate_config_file_renamed_step(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["NAME"] = "other"

    issues = _validate_modified_config(tmp_path, modify)
    assert any("STEPS[0].NAME" in issue for issue in issues)


def test_validate_config_file_dropped_file_field(tmp_path: Path):
    issues = _validate_modified_config(
        tmp_path, lambda data: data["STEPS"][0].pop("TRACKER_CONFIG_FILE")
    )
    assert any("STEPS[0].TRACKER_CONFIG_FILE must be set" in issue for issue in issues)


def test_validate_config_file_wrong_extension(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["HPC_CONFIG_FILE"] = "hpc.json"

    issues = _validate_modified_config(tmp_path, modify)
    assert any(
        "STEPS[0].HPC_CONFIG_FILE must have a .json5 extension" in issue
        for issue in issues
    )


def test_validate_config_file_changed_starting_field(tmp_path: Path):
    def modify(data):
        data["STEPS"][0]["ANALYSIS_LEVEL"] = "group"

    issues = _validate_modified_config(tmp_path, modify)
    assert any("STEPS[0].ANALYSIS_LEVEL" in issue for issue in issues)


def test_curate_config_file_retries_wrong_descriptor_name(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    bad_config = json.loads(json.dumps(VALID_CONFIG))
    bad_config["STEPS"][0]["DESCRIPTOR_FILE"] = "descriptor.json5"
    calls = []

    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        return json.dumps(bad_config if len(calls) == 1 else VALID_CONFIG)

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_file(llm_config, context, max_retries=1)

    assert len(calls) == 2
    assert "got 'descriptor.json5'" in calls[1]
    assert json.loads((config_dir / "config.json").read_text()) == VALID_CONFIG


def test_update_config_with_llm_refreshes_variables(tmp_path: Path, monkeypatch):
    call_prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        call_prompts.append(user_prompt)
        if '"cli"' in user_prompt:
            return json.dumps({"cli": ""})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": ""})
        if "main pipeline configuration file" in user_prompt:
            config = dict(VALID_CONFIG)
            config["VARIABLES"] = {"MY_VARIABLE": "New required path"}
            return json.dumps(config)
        if "INVOCATION_FILE" in user_prompt:
            return json.dumps(VALID_INVOCATION)
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    monkeypatch.setattr(MODULE, "_call_llm", fake_call)

    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    MODULE.update_config_with_llm(
        config_dir,
        config_dir.with_name("curated"),
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )

    invocation_prompt = next(
        prompt
        for prompt in call_prompts
        if prompt.startswith("Produce the complete content of the INVOCATION_FILE")
    )
    assert "MY_VARIABLE" in invocation_prompt
    assert "New required path" in invocation_prompt
    assert len(call_prompts) == 4


def _make_curate_fake(calls):
    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        if "main pipeline configuration file" in user_prompt:
            return json.dumps(VALID_CONFIG)
        assert "DESCRIPTOR_FILE" not in user_prompt
        if '"cli"' in user_prompt:
            return json.dumps({"cli": ""})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": ""})
        if "INVOCATION_FILE" in user_prompt:
            return json.dumps(VALID_INVOCATION)
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    return fake_call


def test_curate_config_files_curates_all_step_files(tmp_path: Path, monkeypatch):
    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0", variables={})
    (config_dir / "invocation.json5").write_text("{}\n")
    (config_dir / "hpc.json5").write_text("{}\n")
    (config_dir / "tracker.json5").write_text("{}\n")

    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    assert len(calls) == 2
    assert "reference file from a previous version" in calls[0]
    assert json.loads((config_dir / "invocation.json5").read_text()) == VALID_INVOCATION
    assert json.loads((config_dir / "hpc.json5").read_text()) == {}
    assert json.loads((config_dir / "tracker.json5").read_text()) == VALID_TRACKER


def test_curate_config_files_copies_hpc_from_reference(tmp_path: Path, monkeypatch):
    root = tmp_path / "pipelines" / "processing"
    reference_dir = _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    reference_hpc = '{"WALLTIME": "01:00:00", "NCPUS": 4}\n'
    (reference_dir / "hpc.json").write_text(reference_hpc)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    assert (config_dir / "hpc.json5").read_text() == reference_hpc
    assert all("HPC_CONFIG_FILE" not in call for call in calls)
    assert len(calls) == 2


def test_curate_config_files_copies_pybids_ignore_from_reference(
    tmp_path: Path, monkeypatch
):
    root = tmp_path / "pipelines" / "processing"
    reference_dir = _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    for pipeline_dir in (reference_dir, config_dir):
        config_path = pipeline_dir / "config.json"
        data = json.loads(config_path.read_text())
        data["STEPS"][0]["PYBIDS_IGNORE_FILE"] = "pybids_ignore.json"
        config_path.write_text(json.dumps(data))
    reference_pybids_ignore = '["(.*_)*+T2w", "(.*_)*+dwi"]\n'
    (reference_dir / "pybids_ignore.json").write_text(reference_pybids_ignore)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    assert (config_dir / "pybids_ignore.json").read_text() == reference_pybids_ignore
    assert all("PYBIDS_IGNORE_FILE" not in call for call in calls)
    assert len(calls) == 2
    assert MODULE._validate_config_file(context) == []


def test_curate_config_files_includes_diff_summary(tmp_path: Path, monkeypatch):
    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.diff_summary = _make_diff_summary(
        context, cli="added --new-flag flag", output_files="new output file"
    )
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    assert "Here is the summary of the differences between the versions:" in calls[0]
    assert "- CLI: added --new-flag flag" in calls[0]
    assert "- Output files: new output file" not in calls[0]


def test_curate_config_files_includes_diff_summary_for_tracker(
    tmp_path: Path, monkeypatch
):
    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.diff_summary = _make_diff_summary(
        context, cli="added --new-flag flag", output_files="new output file"
    )
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    tracker_prompt = calls[1]
    assert "- Output files: new output file" in tracker_prompt
    assert "- CLI: added --new-flag flag" not in tracker_prompt


@pytest.mark.parametrize("bad_response", ["{bad json", ""])
def test_curate_config_files_retries_invalid_then_valid(
    tmp_path: Path, monkeypatch, bad_response
):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    invocation_calls = {"n": 0}
    prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        if "INVOCATION_FILE" in user_prompt:
            invocation_calls["n"] += 1
            if invocation_calls["n"] == 1:
                return bad_response
            return json.dumps(VALID_INVOCATION)
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=1)

    assert invocation_calls["n"] == 2
    assert "previous attempt" in prompts[1].lower()
    assert json.loads((config_dir / "invocation.json5").read_text()) == VALID_INVOCATION


def test_curate_config_files_gives_up_after_max_retries(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    invocation_calls = {"n": 0}

    def fake_call(llm_config, system_prompt, user_prompt):
        if "INVOCATION_FILE" in user_prompt:
            invocation_calls["n"] += 1
            return "{bad json"
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=2)

    assert invocation_calls["n"] == 3


def test_curate_config_files_writes_response_verbatim(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    fenced = "```json\n" + json.dumps(VALID_INVOCATION) + "\n```"

    def fake_call(llm_config, system_prompt, user_prompt):
        if "INVOCATION_FILE" in user_prompt:
            return fenced
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    llm_config = MODULE.LLMConfig(api_key="key", model="model", base_url="url")

    MODULE._curate_config_files(llm_config, context, max_retries=0)

    assert (config_dir / "invocation.json5").read_text() == fenced


def test_update_config_with_llm_end_to_end(tmp_path: Path, monkeypatch):
    calls = []
    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))

    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    MODULE.update_config_with_llm(
        config_dir,
        config_dir.with_name("curated"),
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )

    assert len(calls) == 4


def test_update_config_with_llm_end_to_end_with_diff(tmp_path: Path, monkeypatch):
    calls = []

    def fake_call(llm_config, system_prompt, user_prompt):
        calls.append(user_prompt)
        if '"cli"' in user_prompt:
            return json.dumps({"cli": "new flag"})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": ""})
        if "main pipeline configuration file" in user_prompt:
            return json.dumps(VALID_CONFIG)
        if "INVOCATION_FILE" in user_prompt:
            return json.dumps(VALID_INVOCATION)
        if "HPC_CONFIG_FILE" in user_prompt:
            return "{}"
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    monkeypatch.setattr(MODULE, "_call_llm", fake_call)

    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    MODULE.update_config_with_llm(
        config_dir,
        config_dir.with_name("curated"),
        reference_dir=config_dir.with_name("fmriprep-25.2.4"),
        diff_path=diff_path,
    )

    assert len(calls) == 4
    summary_prompt = next(prompt for prompt in calls if '"output_files"' in prompt)
    assert "Here is the diff between the reference version" in summary_prompt
    invocation_prompt = next(
        prompt
        for prompt in calls
        if prompt.startswith("Produce the complete content of the INVOCATION_FILE")
    )
    assert "Here is the summary of the differences between the versions:" in (
        invocation_prompt
    )
    assert "- CLI: No changes" in invocation_prompt


@pytest.mark.parametrize("diff_file_name", [None, "missing.txt"])
def test_update_config_with_llm_missing_diff_file_raises_before_changes(
    tmp_path: Path, monkeypatch, diff_file_name
):
    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))

    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    original_config = (config_dir / "config.json").read_text()
    diff_path = None if diff_file_name is None else tmp_path / diff_file_name

    with pytest.raises(FileNotFoundError, match="Diff file not found"):
        MODULE.update_config_with_llm(
            config_dir,
            config_dir.with_name("curated"),
            reference_dir=config_dir.with_name("fmriprep-25.2.4"),
            diff_path=diff_path,
        )

    assert calls == []
    assert (config_dir / "config.json").read_text() == original_config
    assert not config_dir.with_name("curated").exists()


def test_update_config_with_llm_existing_output_dir_raises(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))

    root = tmp_path / "pipelines" / "processing"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    output_dir = config_dir.with_name("curated")
    output_dir.mkdir()
    (output_dir / "keep.txt").write_text("previous attempt\n")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    with pytest.raises(FileExistsError, match="Output directory already exists"):
        MODULE.update_config_with_llm(
            config_dir,
            output_dir,
            reference_dir=config_dir.with_name("fmriprep-25.2.4"),
            diff_path=diff_path,
        )

    assert calls == []
    assert [path.name for path in output_dir.iterdir()] == ["keep.txt"]


def test_update_config_with_llm_missing_reference_removes_output_dir(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")
    calls = []
    monkeypatch.setattr(MODULE, "_call_llm", _make_curate_fake(calls))

    root = tmp_path / "pipelines" / "processing"
    config_dir = _make_processing_pipeline(root, "25.3.0")
    output_dir = config_dir.with_name("curated")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    with pytest.raises(FileNotFoundError):
        MODULE.update_config_with_llm(
            config_dir,
            output_dir,
            reference_dir=config_dir.with_name("fmriprep-25.2.4"),
            diff_path=diff_path,
        )

    assert calls == []
    assert not output_dir.exists()


def test_update_config_with_llm_raises_if_validation_issues(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv(MODULE.ENV_LLM_API_KEY, "key")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "model")
    monkeypatch.setenv(MODULE.ENV_LLM_BASE_URL, "url")

    def fake_call(llm_config, system_prompt, user_prompt):
        if '"cli"' in user_prompt:
            return json.dumps({"cli": ""})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": ""})
        return "{bad json"

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)

    root = tmp_path / "pipelines"
    _make_processing_pipeline(root, "25.2.4", ext=".json")
    config_dir = _make_processing_pipeline(root, "25.3.0")
    starting_files = {path.name: path.read_text() for path in config_dir.iterdir()}
    output_dir = config_dir.with_name("curated")
    diff_path = tmp_path / "diff.txt"
    diff_path.write_text("- add --new-flag\n")

    with pytest.raises(RuntimeError, match="step files were not curated"):
        MODULE.update_config_with_llm(
            config_dir,
            output_dir,
            reference_dir=config_dir.with_name("fmriprep-25.2.4"),
            max_retries=0,
            diff_path=diff_path,
        )

    assert {
        path.name: path.read_text() for path in config_dir.iterdir()
    } == starting_files
    assert (output_dir / "config.json").read_text() == "{bad json"


class _FakeResponse:
    def __init__(self, body):
        self.body = body

    def read(self):
        return json.dumps(self.body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code, headers=None):
    import email.message
    import io
    import urllib.error

    message = email.message.Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return urllib.error.HTTPError("url", code, "error", message, io.BytesIO(b"oops"))


def _patch_urlopen(monkeypatch, outcomes):
    """Make urlopen raise or return each of ``outcomes`` in turn."""
    calls = []
    sleeps = []

    def fake_urlopen(request, timeout):
        calls.append(timeout)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResponse(outcome)

    monkeypatch.setattr(MODULE.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(MODULE.time, "sleep", sleeps.append)
    return calls, sleeps


LLM_CONFIG = MODULE.LLMConfig(api_key="key", model="model", base_url="http://llm")
OK_BODY = {"choices": [{"message": {"content": "hello"}}]}


def test_call_llm_sets_timeout(monkeypatch):
    calls, sleeps = _patch_urlopen(monkeypatch, [OK_BODY])

    assert MODULE._call_llm(LLM_CONFIG, "system", "user") == "hello"
    assert calls == [MODULE.LLM_TIMEOUT_SECONDS]
    assert sleeps == []


@pytest.mark.parametrize(
    "error",
    [
        _http_error(429),
        _http_error(503),
        MODULE.urllib.error.URLError("connection refused"),
        TimeoutError("timed out"),
    ],
)
def test_call_llm_retries_transient_errors(monkeypatch, error):
    calls, sleeps = _patch_urlopen(monkeypatch, [error, error, OK_BODY])

    assert MODULE._call_llm(LLM_CONFIG, "system", "user") == "hello"
    assert len(calls) == 3
    assert sleeps == [
        MODULE.LLM_RETRY_DELAY_SECONDS,
        MODULE.LLM_RETRY_DELAY_SECONDS * 2,
    ]


def test_call_llm_uses_retry_after_header(monkeypatch):
    _, sleeps = _patch_urlopen(
        monkeypatch, [_http_error(429, {"Retry-After": "7"}), OK_BODY]
    )

    MODULE._call_llm(LLM_CONFIG, "system", "user")

    assert sleeps == [7]


def test_call_llm_does_not_retry_client_errors(monkeypatch):
    calls, sleeps = _patch_urlopen(monkeypatch, [_http_error(401)])

    with pytest.raises(RuntimeError, match="HTTP 401: oops"):
        MODULE._call_llm(LLM_CONFIG, "system", "user")
    assert len(calls) == 1
    assert sleeps == []


def test_call_llm_gives_up_after_max_attempts(monkeypatch):
    n_attempts = MODULE.LLM_MAX_REQUEST_ATTEMPTS
    calls, sleeps = _patch_urlopen(monkeypatch, [_http_error(502)] * n_attempts)

    with pytest.raises(RuntimeError, match=f"after {n_attempts} attempts: HTTP 502"):
        MODULE._call_llm(LLM_CONFIG, "system", "user")
    assert len(calls) == n_attempts
    assert len(sleeps) == n_attempts - 1


@pytest.mark.parametrize(
    "message",
    [{"content": None}, {"content": ""}, {"role": "assistant"}],
)
def test_call_llm_returns_empty_text_without_content(monkeypatch, message):
    _patch_urlopen(
        monkeypatch, [{"choices": [{"message": message, "finish_reason": "length"}]}]
    )

    assert MODULE._call_llm(LLM_CONFIG, "system", "user") == ""


@pytest.mark.parametrize(
    "body",
    [{}, {"choices": []}, {"choices": [{}]}, {"error": {"message": "overloaded"}}],
)
def test_call_llm_rejects_malformed_response(monkeypatch, body):
    _patch_urlopen(monkeypatch, [body])

    with pytest.raises(RuntimeError, match="Unexpected LLM response"):
        MODULE._call_llm(LLM_CONFIG, "system", "user")


def test_lazy_diff_summary_retries_empty_response(monkeypatch):
    responses = iter(["", json.dumps({"key": "summary"})])
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: next(responses))

    assert MODULE._summarize_section(LLM_CONFIG, "prompt", "key", 1) == "summary"


def _curated_context(tmp_path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    context.pipeline_tools_command = "fake-pipeline-tools"
    for entry in context.new_files.values():
        context.file_outcomes.append(
            MODULE.FileOutcome(
                path=entry.path,
                role=entry.role,
                step_name=entry.step_name,
                action="curated",
                n_attempts=1,
                passed=True,
            )
        )
    return context


def test_run_pipeline_tools_reads_report(tmp_path: Path, pipeline_tools):
    context = _curated_context(tmp_path)
    pipeline_tools.reports = [
        [
            _finding("static/nipoppy/invocation", "bad input", "invocation.json5"),
            _finding(
                "static/convention/x", "style", severity="warning", blocking=False
            ),
            _finding(
                "simulation/command-diff", "differs", severity="warning", blocking=False
            ),
            _finding("static/safety/y", "noted", severity="info", blocking=False),
        ]
    ]
    pipeline_tools.command_diff = {"default": "+--new-flag"}

    result = MODULE._run_pipeline_tools(context)

    assert result.errors == [
        MODULE.ToolFinding("static/nipoppy/invocation", "bad input", "invocation.json5")
    ]
    assert result.warnings == [MODULE.ToolFinding("static/convention/x", "style")]
    assert result.command_diff == {"default": "+--new-flag"}
    (args,) = pipeline_tools.calls
    assert args[1:3] == ["check", str(context.new_config_dir)]
    assert args[args.index("--tiers") + 1] == "static,simulation"
    assert args[args.index("--reference") + 1] == str(context.reference_config_dir)


def test_run_pipeline_tools_cannot_run(tmp_path: Path, pipeline_tools):
    context = _curated_context(tmp_path)
    pipeline_tools.returncode = 2

    result = MODULE._run_pipeline_tools(context)

    (error,) = result.errors
    assert "couldn't run the checks (exit code 2)" in error.message
    assert error.message.endswith("boom")


def test_check_and_fix_recurates_reported_files(
    tmp_path: Path, monkeypatch, pipeline_tools
):
    context = _curated_context(tmp_path)
    pipeline_tools.reports = [
        [
            _finding(
                "static/nipoppy/invocation", "bar: Field required", "invocation.json5"
            ),
            _finding("simulation/variables", "missing X", "config.json"),
        ],
        [_finding("simulation/variables", "missing X", "config.json")],
    ]
    prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        return json.dumps(VALID_INVOCATION)

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)

    MODULE._check_and_fix_with_pipeline_tools(LLM_CONFIG, context, max_retries=3)

    # config.json isn't curated in this loop, so only the invocation is retried
    (prompt,) = prompts
    assert prompt.startswith("Produce the complete content of the INVOCATION_FILE")
    assert (
        "static/nipoppy/invocation in invocation.json5: bar: Field required" in prompt
    )
    assert len(pipeline_tools.calls) == 2
    assert [f.check_id for f in context.pipeline_tools.errors] == [
        "simulation/variables"
    ]
    outcome = next(o for o in context.file_outcomes if o.role == "INVOCATION_FILE")
    assert (outcome.n_attempts, outcome.passed) == (2, True)


def test_check_and_fix_gives_up_after_max_retries(
    tmp_path: Path, monkeypatch, pipeline_tools
):
    context = _curated_context(tmp_path)
    error = _finding("static/nipoppy/step-files", "bad tracker", "tracker.json5")
    pipeline_tools.reports = [[error], [error], [error]]
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: json.dumps(VALID_TRACKER))

    MODULE._check_and_fix_with_pipeline_tools(LLM_CONFIG, context, max_retries=2)

    assert len(pipeline_tools.calls) == 3
    outcome = next(o for o in context.file_outcomes if o.role == "TRACKER_CONFIG_FILE")
    assert (outcome.n_attempts, outcome.passed) == (3, False)
    assert MODULE._validate_output(context) == [
        "static/nipoppy/step-files in tracker.json5: bad tracker"
    ]


def test_check_and_fix_without_retries_only_checks(
    tmp_path: Path, monkeypatch, pipeline_tools
):
    context = _curated_context(tmp_path)
    pipeline_tools.reports = [
        [_finding("static/nipoppy/invocation", "bad", "invocation.json5")]
    ]
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: pytest.fail("no LLM call"))

    MODULE._check_and_fix_with_pipeline_tools(LLM_CONFIG, context, max_retries=0)

    assert len(pipeline_tools.calls) == 1
    assert len(context.pipeline_tools.errors) == 1


def test_curate_config_file_raises_after_max_retries(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    _set_empty_diff_summary(context)
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: "{not json")

    with pytest.raises(RuntimeError, match="step files were not curated"):
        MODULE._curate_config_file(LLM_CONFIG, context, max_retries=1)


@pytest.mark.parametrize("without_descriptor", ["reference", "new"])
def test_descriptor_diff_without_descriptor(tmp_path: Path, without_descriptor):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    reference_dir = config_dir.with_name("fmriprep-25.2.4")
    dir_to_change = reference_dir if without_descriptor == "reference" else config_dir
    config_path = dir_to_change / "config.json"
    data = json.loads(config_path.read_text())
    # Nipoppy requires the descriptor and invocation files to be set together
    del data["STEPS"][0]["DESCRIPTOR_FILE"]
    del data["STEPS"][0]["INVOCATION_FILE"]
    config_path.write_text(json.dumps(data))

    context = _build_context(config_dir, reference_dir=reference_dir)

    assert context.descriptor_diff is None


TRACKER_PROMPT = "Produce the complete content of the TRACKER_CONFIG_FILE"


def _run_with_edited_configs(
    tmp_path,
    monkeypatch,
    edit_starting=None,
    edit_reference=None,
    invocation_response=json.dumps(VALID_INVOCATION),
    **kwargs,
):
    """Run the update with edited starting or reference configs.

    The fake LLM returns the reference config's STEPS in the curated config and
    ``invocation_response`` for invocation files. ``kwargs`` are passed to
    update_config_with_llm. Returns the output directory and the prompts sent to
    the LLM.
    """
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    reference_dir = config_dir.with_name("fmriprep-25.2.4")
    for dir_to_edit, edit in (
        (config_dir, edit_starting),
        (reference_dir, edit_reference),
    ):
        if edit is not None:
            config_path = dir_to_edit / "config.json"
            data = json.loads(config_path.read_text())
            edit(dir_to_edit, data)
            config_path.write_text(json.dumps(data))
    reference_steps = json.loads((reference_dir / "config.json").read_text())["STEPS"]
    curated_config = json.loads(json.dumps(VALID_CONFIG))
    curated_config["STEPS"] = [
        {
            key: (
                value.replace(".json", ".json5")
                if key.endswith("_FILE") and key != "DESCRIPTOR_FILE"
                else value
            )
            for key, value in step.items()
        }
        for step in reference_steps
    ]
    prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        if '"cli"' in user_prompt:
            return json.dumps({"cli": ""})
        if '"output_files"' in user_prompt:
            return json.dumps({"output_files": ""})
        if "main pipeline configuration file" in user_prompt:
            return json.dumps(curated_config)
        if "INVOCATION_FILE" in user_prompt:
            return invocation_response
        if "TRACKER_CONFIG_FILE" in user_prompt:
            return json.dumps(VALID_TRACKER)
        raise AssertionError(f"Unexpected prompt: {user_prompt}")

    for name in (MODULE.ENV_LLM_API_KEY, MODULE.ENV_LLM_MODEL, MODULE.ENV_LLM_BASE_URL):
        monkeypatch.setenv(name, "value")
    monkeypatch.setenv(MODULE.ENV_LLM_MODEL, "test-model")
    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    diff_path = tmp_path / "source.diff"
    diff_path.write_text("")
    output_dir = tmp_path / "curated"
    MODULE.update_config_with_llm(
        config_dir, output_dir, reference_dir, diff_path, max_retries=0, **kwargs
    )
    return output_dir, prompts


def test_update_config_with_llm_curates_file_missing_from_starting_config(
    tmp_path: Path, monkeypatch
):
    def remove_tracker(config_dir, data):
        del data["STEPS"][0]["TRACKER_CONFIG_FILE"]
        (config_dir / "tracker.json5").unlink()

    output_dir, prompts = _run_with_edited_configs(
        tmp_path, monkeypatch, edit_starting=remove_tracker
    )

    (tracker_prompt,) = [prompt for prompt in prompts if TRACKER_PROMPT in prompt]
    reference_tracker = (tmp_path / "fmriprep-25.2.4" / "tracker.json").read_text()
    assert f"replaced:\n{reference_tracker}" in tracker_prompt
    assert json.loads((output_dir / "tracker.json5").read_text()) == VALID_TRACKER


def test_update_config_with_llm_removes_files_unused_by_reference(
    tmp_path: Path, monkeypatch
):
    def remove_tracker(config_dir, data):
        del data["STEPS"][0]["TRACKER_CONFIG_FILE"]
        (config_dir / "tracker.json").unlink()

    output_dir, prompts = _run_with_edited_configs(
        tmp_path, monkeypatch, edit_reference=remove_tracker
    )

    assert not (output_dir / "tracker.json5").exists()
    assert not any(TRACKER_PROMPT in prompt for prompt in prompts)
    assert (output_dir / "invocation.json5").exists()


def test_curate_file_retry_prompt_has_only_latest_attempt(tmp_path: Path, monkeypatch):
    responses = iter(["first bad", "second bad", "{}"])
    prompts = []

    def fake_call(llm_config, system_prompt, user_prompt):
        prompts.append(user_prompt)
        return next(responses)

    monkeypatch.setattr(MODULE, "_call_llm", fake_call)
    path = tmp_path / "file.json5"

    def validate():
        content = path.read_text()
        return [] if content == "{}" else [f"issue with {content}"]

    passed, n_attempts = MODULE._curate_file(
        LLM_CONFIG, path, lambda: "original prompt", validate, max_retries=2
    )

    assert passed
    assert n_attempts == 3
    assert prompts[0] == "original prompt"
    for prompt, previous in zip(prompts[1:], ["first bad", "second bad"]):
        assert prompt.startswith("original prompt\n\n")
        assert f"It produced this:\n{previous}\n" in prompt
        assert f"- issue with {previous}" in prompt
    assert "first bad" not in prompts[2]


def test_build_retry_prompt_empty_response():
    prompt = MODULE._build_retry_prompt("prompt", "", ["issue"])

    assert "It produced this:\n(empty response)\n" in prompt


@pytest.mark.parametrize("value,expected", [("0", 0), ("2", 2)])
def test_parser_max_retries(value, expected):
    args = MODULE._build_parser().parse_args(
        ["starting", "--output-dir", "out", "--reference-dir", "ref"]
        + ["--diff-file", "diff", "--max-retries", value]
    )

    assert args.max_retries == expected


@pytest.mark.parametrize("value", ["-1", "two"])
def test_parser_rejects_invalid_max_retries(value, capsys):
    with pytest.raises(SystemExit):
        MODULE._build_parser().parse_args(
            ["starting", "--output-dir", "out", "--reference-dir", "ref"]
            + ["--diff-file", "diff", "--max-retries", value]
        )

    assert "--max-retries" in capsys.readouterr().err


def _remove_tracker(config_dir, data):
    del data["STEPS"][0]["TRACKER_CONFIG_FILE"]
    for file_name in ("tracker.json", "tracker.json5"):
        (config_dir / file_name).unlink(missing_ok=True)


def _table_row(description, file_name):
    (row,) = [line for line in description.splitlines() if f"| `{file_name}` |" in line]
    return row


def test_pr_description_after_successful_run(tmp_path: Path, monkeypatch):
    pr_path = tmp_path / "pr-description.md"

    _run_with_edited_configs(tmp_path, monkeypatch, pr_description_path=pr_path)

    description = pr_path.read_text()
    assert description.startswith("## Add fmriprep 25.3.0\n")
    assert "the LLM `test-model` using version 25.2.4" in description
    assert "with up to 0 retries per file" in description
    assert "### Upstream changes" in description
    # a single step needs no step column
    assert "| File | Role | Action | Changes | LLM attempts |" in description
    assert _table_row(description, "config.json").startswith(
        "| `config.json` | pipeline config | curated | +"
    )
    assert _table_row(description, "config.json").endswith("| 1 |")
    assert _table_row(description, "hpc.json5") == (
        "| `hpc.json5` | HPC config | copied from reference | identical |  |"
    )
    assert _table_row(description, "descriptor.json").startswith(
        "| `descriptor.json` | Boutiques descriptor | generated, not curated | "
    )
    assert ":white_check_mark: All checks passed." in description
    assert "### Config file diffs against 25.2.4" in description
    assert "<summary>config.json</summary>" in description
    assert "<summary>descriptor.json</summary>" not in description
    assert "<summary>hpc.json5</summary>" not in description
    assert "### Run details" in description


def test_pr_description_pipeline_tools_section(
    tmp_path: Path, monkeypatch, pipeline_tools
):
    pr_path = tmp_path / "pr-description.md"
    pipeline_tools.reports = [
        [_finding("static/convention/x", "style", "config.json", "warning", False)]
    ]
    pipeline_tools.command_diff = {"default": "+--new-flag"}

    _run_with_edited_configs(tmp_path, monkeypatch, pr_description_path=pr_path)

    description = pr_path.read_text()
    assert "### nipoppy-pipeline-tools" in description
    assert "- static/convention/x in config.json: style" in description
    assert (
        "compared with 25.2.4:\n\n```diff\n# default\n+--new-flag\n```" in description
    )


def test_pr_description_without_pipeline_tools_findings(tmp_path: Path, monkeypatch):
    pr_path = tmp_path / "pr-description.md"

    _run_with_edited_configs(tmp_path, monkeypatch, pr_description_path=pr_path)

    assert "### nipoppy-pipeline-tools" not in pr_path.read_text()


def test_pr_description_lists_created_and_removed_files(tmp_path: Path, monkeypatch):
    starting_pr_path = tmp_path / "starting" / "pr.md"
    reference_pr_path = tmp_path / "reference" / "pr.md"

    _run_with_edited_configs(
        tmp_path / "starting",
        monkeypatch,
        edit_starting=_remove_tracker,
        pr_description_path=starting_pr_path,
    )
    _run_with_edited_configs(
        tmp_path / "reference",
        monkeypatch,
        edit_reference=_remove_tracker,
        pr_description_path=reference_pr_path,
    )

    created_row = _table_row(starting_pr_path.read_text(), "tracker.json5")
    assert "| tracker | created from reference, then curated |" in created_row
    assert created_row.endswith("| 1 |")
    reference_description = reference_pr_path.read_text()
    assert _table_row(reference_description, "tracker.json5") == (
        "| `tracker.json5` | tracker | removed |  |  |"
    )
    assert "<summary>tracker.json5</summary>" not in reference_description


def test_pr_description_written_when_curation_fails(tmp_path: Path, monkeypatch):
    pr_path = tmp_path / "pr-description.md"

    with pytest.raises(RuntimeError, match="issues after curation"):
        _run_with_edited_configs(
            tmp_path,
            monkeypatch,
            invocation_response="{bad json",
            pr_description_path=pr_path,
        )

    description = pr_path.read_text()
    assert _table_row(description, "invocation.json5").endswith("| 1 (failed) |")
    assert ":x: The curated config still has issues:" in description
    assert "- File is not valid JSON: invocation.json5 (" in description
    assert str(tmp_path) not in description


def test_pr_description_written_when_run_stops_early(tmp_path: Path, monkeypatch):
    pr_path = tmp_path / "pr-description.md"
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: "{bad json")
    for name in (MODULE.ENV_LLM_API_KEY, MODULE.ENV_LLM_MODEL, MODULE.ENV_LLM_BASE_URL):
        monkeypatch.setenv(name, "value")
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    diff_path = tmp_path / "source.diff"
    diff_path.write_text("")

    with pytest.raises(RuntimeError, match="step files were not curated"):
        MODULE.update_config_with_llm(
            config_dir,
            tmp_path / "curated",
            config_dir.with_name("fmriprep-25.2.4"),
            diff_path,
            max_retries=0,
            pr_description_path=pr_path,
        )

    description = pr_path.read_text()
    assert "- The run stopped early: Failed to curate" in description
    assert _table_row(description, "config.json").endswith("| 1 (failed) |")


def test_pr_description_not_written_without_path(tmp_path: Path, monkeypatch):
    output_dir, _ = _run_with_edited_configs(tmp_path, monkeypatch)

    assert not list(tmp_path.rglob("*.md"))
    assert output_dir.exists()


def test_pr_description_cuts_off_long_diffs(tmp_path: Path, monkeypatch):
    pr_path = tmp_path / "pr-description.md"
    monkeypatch.setattr(MODULE, "PR_DESCRIPTION_MAX_CHARS", 3000)
    long_invocation = {"foo": "a" * 5000, "bar": "b"}

    _run_with_edited_configs(
        tmp_path,
        monkeypatch,
        invocation_response=json.dumps(long_invocation),
        pr_description_path=pr_path,
    )

    description = pr_path.read_text()
    assert len(description) <= 3000
    assert "... (diff cut off, too long)" in description


RUN_VARIABLES = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")


def test_pr_description_run_details(tmp_path: Path, monkeypatch):
    # GitHub Actions sets these, which adds a link to the run.
    for name in RUN_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    monkeypatch.setattr(
        MODULE,
        "RUN_STATS",
        MODULE.RunStats(n_llm_calls=5, llm_seconds=185.4, n_request_retries=2),
    )

    description = MODULE._build_pr_description(context, [])

    assert "- LLM calls: 5\n" in description
    assert "- Time spent on LLM requests: 3 min 05 s\n" in description
    assert "- Retried API requests: 2" in description
    assert "#### Command line\n\n_not computed_" in description
    assert "- Total time: " in description
    assert "Workflow run" not in description


def test_pr_description_run_link(tmp_path: Path, monkeypatch):
    for name, value in zip(RUN_VARIABLES, ("https://github.com", "org/repo", "42")):
        monkeypatch.setenv(name, value)
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )

    description = MODULE._build_pr_description(context, [])

    assert (
        "- [Workflow run](https://github.com/org/repo/actions/runs/42)" in description
    )


def test_pr_description_links(tmp_path: Path, monkeypatch):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.github_repo = "nipreps/fmriprep"
    context.version_source = "releases"
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/configs")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")

    description = MODULE._build_pr_description(context, [])

    assert (
        "[release notes](https://github.com/nipreps/fmriprep/releases/tag/25.3.0)"
        in description
    )
    assert (
        "[all changes](https://github.com/nipreps/fmriprep/compare/25.2.4...25.3.0)"
        in description
    )
    assert (
        "- [Workflow run](https://github.com/owner/configs/actions/runs/123)"
        in description
    )


def test_pr_description_no_release_notes_for_tags(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.github_repo = "nipreps/fmriprep"
    context.version_source = "tags"

    description = MODULE._build_pr_description(context, [])

    assert "release notes" not in description
    compare_url = "https://github.com/nipreps/fmriprep/compare/25.2.4...25.3.0"
    assert f"See [all changes]({compare_url})." in description


def test_pr_description_step_column_with_several_steps(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )
    context.file_outcomes = [
        MODULE.FileOutcome(
            path=config_dir / f"{step}.json5",
            role="INVOCATION_FILE",
            step_name=step,
            action="removed",
        )
        for step in ("prepare", "convert")
    ]

    description = MODULE._build_pr_description(context, [])

    assert "| File | Step | Role | Action | Changes | LLM attempts |" in description
    assert _table_row(description, "convert.json5") == (
        "| `convert.json5` | convert | invocation | removed |  |  |"
    )


@pytest.mark.parametrize(
    "diff,expected",
    [
        (None, ""),
        ("", "identical"),
        ("--- a\n+++ b\n@@ -1,2 +1,2 @@\n-old\n+new\n+added\n same", "+2 / -1"),
    ],
)
def test_format_line_changes(diff, expected):
    assert MODULE._format_line_changes(diff) == expected


def test_call_llm_updates_run_stats(monkeypatch):
    monkeypatch.setattr(MODULE, "RUN_STATS", MODULE.RunStats())
    _patch_urlopen(monkeypatch, [_http_error(503), OK_BODY])

    MODULE._call_llm(LLM_CONFIG, "system", "user")

    assert MODULE.RUN_STATS.n_llm_calls == 1
    assert MODULE.RUN_STATS.n_request_retries == 1
    assert MODULE.RUN_STATS.llm_seconds > 0


def test_descriptor_diff_ignores_formatting(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    reference_dir = config_dir.with_name("fmriprep-25.2.4")
    descriptor_path = reference_dir / "descriptor.json"
    descriptor = json.loads(descriptor_path.read_text())
    # same content, other key order and indentation
    descriptor_path.write_text(json.dumps(dict(reversed(descriptor.items())), indent=4))

    context = _build_context(config_dir, reference_dir=reference_dir)

    assert context.descriptor_diff == ""


def test_descriptor_diff_shows_changed_values(tmp_path: Path):
    config_dir = _make_processing_pipeline_with_reference(tmp_path)
    descriptor_path = config_dir / "descriptor.json"
    descriptor = json.loads(descriptor_path.read_text())
    descriptor["inputs"][0]["optional"] = True
    descriptor_path.write_text(json.dumps(descriptor, indent=4))

    context = _build_context(
        config_dir, reference_dir=config_dir.with_name("fmriprep-25.2.4")
    )

    changed_lines = [
        line for line in context.descriptor_diff.splitlines() if line[:1] in "+-"
    ]
    assert '-      "optional": false,' in changed_lines
    assert '+      "optional": true,' in changed_lines


@pytest.mark.parametrize(
    "level,expected",
    [
        (MODULE.logging.INFO, "INFO:test:done"),
        (MODULE.logging.WARNING, "::warning::done"),
        (MODULE.logging.ERROR, "::error::done"),
    ],
)
def test_github_actions_formatter(level, expected):
    formatter = MODULE._GitHubActionsFormatter(MODULE.logging.BASIC_FORMAT)
    record = MODULE.logging.LogRecord("test", level, "", 0, "done", None, None)

    assert formatter.format(record) == expected


def test_github_actions_formatter_escapes_newlines():
    formatter = MODULE._GitHubActionsFormatter("%(message)s")
    record = MODULE.logging.LogRecord(
        "test", MODULE.logging.WARNING, "", 0, "50% bad\nnext", None, None
    )

    assert formatter.format(record) == "::warning::50%25 bad%0Anext"


def test_curate_file_logs_attempts_and_issues(tmp_path: Path, monkeypatch, caplog):
    responses = iter(["bad", "{}"])
    monkeypatch.setattr(MODULE, "_call_llm", lambda *args: next(responses))
    path = tmp_path / "file.json5"

    def validate():
        return [] if path.read_text() == "{}" else ["first issue", "second issue"]

    with caplog.at_level(MODULE.logging.INFO):
        MODULE._curate_file(LLM_CONFIG, path, lambda: "prompt", validate, 1)

    assert "Requesting file.json5 from the LLM (attempt 1 of 2)." in caplog.messages
    assert (
        "file.json5 has issues (attempt 1 of 2):\n  - first issue\n  - second issue"
        in caplog.messages
    )
    assert "Curated file.json5 in 2 attempts." in caplog.messages


def test_log_group_in_github_actions(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    with MODULE._log_group("file.json5"):
        pass

    assert capsys.readouterr().err == "::group::file.json5\n::endgroup::\n"


def test_log_group_outside_github_actions(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    with MODULE._log_group("file.json5"):
        pass

    assert capsys.readouterr().err == ""


def test_update_config_with_llm_logs_run_summary(tmp_path: Path, monkeypatch, caplog):
    with caplog.at_level(MODULE.logging.INFO):
        _run_with_edited_configs(tmp_path, monkeypatch)

    summary = caplog.messages[-1]
    assert summary.startswith("Finished in ")
    # the fake LLM does not count calls
    assert summary.endswith(
        "LLM calls: 3 files curated, 1 copied, 0 removed; validation passed."
    )
    assert "Validating the curated config." in caplog.messages
