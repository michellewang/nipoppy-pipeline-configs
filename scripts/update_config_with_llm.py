#!/usr/bin/env python3
"""Update pipeline config files using a provider-agnostic LLM."""

import argparse
import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import json5
from nipoppy.config.pipeline import BasePipelineConfig
from nipoppy.layout import DatasetLayout
from nipoppy.pipeline_validation import PIPELINE_TYPE_TO_CLASS

logger = logging.getLogger(__name__)

ENV_LLM_API_KEY = "LLM_API_KEY"
ENV_LLM_MODEL = "LLM_MODEL"
ENV_LLM_BASE_URL = "LLM_BASE_URL"

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SUBSTITUTIONS_REFERENCE = REPO_ROOT / "data" / "substitutions_reference.json"
DEFAULT_N_MAX_RETRIES = 3
DEFAULT_LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# LLM API requests
LLM_TIMEOUT_SECONDS = 300
LLM_MAX_REQUEST_ATTEMPTS = 4
LLM_RETRY_DELAY_SECONDS = 10
# rate limits and server errors that may succeed when retried
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}

# pipeline config file
CONFIG_FILENAME = DatasetLayout.fname_pipeline_config

# step file names that are referenced in a pipeline config
STEP_FILE_KEYS = [
    "INVOCATION_FILE",
    "HPC_CONFIG_FILE",
    "TRACKER_CONFIG_FILE",
]

# extension that curated step files (other than the descriptor) must have
STEP_FILE_EXTENSION = ".json5"

# step file that keeps the reference file name and content
PYBIDS_IGNORE_FILE_KEY = "PYBIDS_IGNORE_FILE"

# step files copied from the reference version instead of being curated by the LLM
COPIED_STEP_FILE_KEYS = ("HPC_CONFIG_FILE", PYBIDS_IGNORE_FILE_KEY)

# config fields that must be kept identical to the starting config
IMMUTABLE_CONFIG_FIELDS = ("NAME", "VERSION", "PIPELINE_TYPE", "SCHEMA_VERSION")

# leftover markers in starting files that indicate unfilled values
INVOCATION_PLACEHOLDER_PATTERN = re.compile(
    r"example_[a-zA-Z0-9_]+|/path/to/[a-zA-Z0-9_]+"
)
TRACKER_PLACEHOLDER_MARKER = "_example.txt"

# GitHub limit
PR_DESCRIPTION_MAX_CHARS = 65536

# nipoppy-pipeline-tools checks of the curated config. It reads its settings from
# .nipoppy-pipeline-tools/ in the repo root.
PIPELINE_TOOLS_COMMAND = "nipoppy-pipeline-tools"
PIPELINE_TOOLS_TIERS = "static,simulation"
# shown in the PR description instead of as a warning
PIPELINE_TOOLS_COMMAND_DIFF_CHECK = "simulation/command-diff"
# lines of the command's error output kept when it can't run the checks
PIPELINE_TOOLS_ERROR_LINES = 20

# step files that the LLM curates, so it can fix what nipoppy-pipeline-tools reports
CURATED_STEP_FILE_KEYS = ("INVOCATION_FILE", "TRACKER_CONFIG_FILE")

# file roles as shown in the PR description
ROLE_LABELS = {
    "CONFIG_FILE": "pipeline config",
    "DESCRIPTOR_FILE": "Boutiques descriptor",
    "INVOCATION_FILE": "invocation",
    "HPC_CONFIG_FILE": "HPC config",
    "TRACKER_CONFIG_FILE": "tracker",
    PYBIDS_IGNORE_FILE_KEY: "PyBIDS ignore patterns",
}

# keys of the structured diff summary produced by the LLM
DIFF_SUMMARY_KEYS = ("cli", "output_files")
DIFF_SUMMARY_LABELS = {"cli": "command-line", "output_files": "output file"}

# which diff summary sections are relevant to each curated file role
DIFF_SUMMARY_SECTIONS_BY_ROLE = {
    "INVOCATION_FILE": ("cli",),
    "TRACKER_CONFIG_FILE": ("output_files",),
    "CONFIG_FILE": (),
}

SYSTEM_PROMPT = (
    "You are an expert at standardizing and processing neuroimaging (e.g., MRI) data. "
    "You are well-versed in the open neuroinformatics ecosystem and familiar with "
    "standard pipelines in the field. "
    "You always follow the user's instructions exactly and "
    "always output only valid JSON5 content ('//' comments are allowed) "
    "without markdown, explanations, or code fences."
)

ROLE_GUIDANCE = {
    "INVOCATION_FILE": (
        "This is a Boutiques invocation file for the pipeline's descriptor. "
        "Provide a concrete value for every required input, replacing placeholders "
        "such as 'example_<name>' and '/path/to/<name>'. Include an optional input "
        "only if its value differs from the default in the descriptor. Use the "
        "Nipoppy template variables in the substitutions section below for dataset "
        "paths. Never hardcode paths."
    ),
    "HPC_CONFIG_FILE": (
        "This is a job scheduler configuration file. Provide sensible values "
        "for walltime, CPU core count, and memory."
    ),
    "TRACKER_CONFIG_FILE": (
        "This file lists the output files that show a participant and session were "
        "processed, as paths relative to the pipeline's output directory. Start "
        "from the paths in the reference file and do not add new tracked outputs. "
        "Use the summary of changes to update the paths: change a path if the file "
        "was renamed or moved, and remove a path if the pipeline no longer produces "
        "the file. Keep all other paths unchanged. Replace the example output "
        "filename '*_example.txt' with these paths."
    ),
    "CONFIG_FILE": (
        "This is the main pipeline configuration file. Keep the NAME, VERSION, "
        "PIPELINE_TYPE, and SCHEMA_VERSION fields unchanged. Make changes only to "
        "CONTAINER_CONFIG (for example BIND_PATHS and ENV_VARS), STEPS and "
        "VARIABLES. Prefer reusing existing variables from the reference file. "
        "The STEPS field must have the same number of steps as the reference file, "
        "with the same step names. File names must have the .json5 extension, "
        "except DESCRIPTOR_FILE, which must keep the file name from the current "
        "file, and PYBIDS_IGNORE_FILE, which must keep the file name from the "
        "reference file. Other non-file fields must keep their current value "
        "unless the reference file defines a value."
    ),
}

# sections of the substitutions reference relevant to each curated file role
SUBSTITUTIONS_SECTIONS_BY_ROLE = {
    "INVOCATION_FILE": ("common-substitutions", "pipeline-configuration-files"),
    "TRACKER_CONFIG_FILE": (
        "common-substitutions",
        "pipeline-configuration-files",
        "tracker-configuration-files",
    ),
    "CONFIG_FILE": ("common-substitutions", "pipeline-configuration-files"),
}

# pipeline type to invocation-file substitution section
PIPELINE_TYPE_SUBSTITUTIONS_SECTIONS = {
    "bidsification": "bidsification-pipeline-invocation-files",
    "processing": "processing-pipeline-invocation-files",
    "extraction": "extraction-pipeline-invocation-files",
}


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for the LLM."""

    api_key: str
    model: str
    base_url: str


@dataclass(frozen=True)
class FileEntry:
    """A config file referenced by a pipeline step."""

    role: str
    path: Path
    step_name: str
    descriptor_path: Path | None = None


@dataclass
class FileOutcome:
    """Summary of what the run did with one file in the output directory."""

    path: Path
    role: str
    step_name: str
    action: str
    # path of the reference version of the file, used for the PR description diff
    reference_path: Path | None = None
    n_attempts: int = 0
    passed: bool | None = None


@dataclass
class RunStats:
    """LLM usage over one run."""

    n_llm_calls: int = 0
    llm_seconds: float = 0.0
    n_request_retries: int = 0
    start_time: float = field(default_factory=time.monotonic)


RUN_STATS = RunStats()


@dataclass(frozen=True)
class ToolFinding:
    """A finding of nipoppy-pipeline-tools.

    ``file`` is relative to the pipeline directory, or None if the finding is
    about the whole pipeline.
    """

    check_id: str
    message: str
    file: str | None = None


@dataclass
class PipelineToolsResult:
    """Findings of nipoppy-pipeline-tools for the curated config.

    ``errors`` block the PR. ``command_diff`` maps step names to the changes in
    the rendered command line against the reference version.
    """

    errors: list[ToolFinding] = field(default_factory=list)
    warnings: list[ToolFinding] = field(default_factory=list)
    command_diff: dict[str, str] = field(default_factory=dict)


class LazyDiffSummary:
    """A diff summary whose sections are computed on first access."""

    def __init__(
        self, llm_config: LLMConfig, context: "Context", max_retries: int
    ) -> None:
        self.llm_config = llm_config
        self.context = context
        self.max_retries = max_retries
        self._cli: str | None = None
        self._output_files: str | None = None

    @property
    def cli(self) -> str:
        """Summarize CLI changes, computing and caching on first access."""
        if self._cli is None:
            if self.context.descriptor_diff:
                self._cli = _summarize_section(
                    self.llm_config,
                    _build_cli_summary_prompt(self.context),
                    "cli",
                    self.max_retries,
                )
            else:
                self._cli = "No changes"
        return self._cli

    @property
    def output_files(self) -> str:
        """Summarize output file changes, computing and caching on first access."""
        if self._output_files is None:
            if self.context.diff is None:
                raise ValueError(
                    "A diff file is required to summarize the differences between "
                    "versions."
                )
            self._output_files = _summarize_section(
                self.llm_config,
                _build_output_files_summary_prompt(self.context),
                "output_files",
                self.max_retries,
            )
        return self._output_files

    def computed_sections(self) -> dict[str, str | None]:
        """Return the sections computed so far, as a dict with None if not computed."""
        return {"cli": self._cli, "output_files": self._output_files}


@dataclass
class Context:
    """Context related to a pipeline."""

    pipeline_name: str
    pipeline_version: str
    pipeline_type: str
    new_config_dir: Path
    new_variables: dict[str, str]
    new_files: dict[str, FileEntry]
    reference_version: str
    reference_config_dir: Path
    reference_files: dict[str, FileEntry]
    reference_config_data: dict
    starting_config: dict
    diff: str | None
    diff_summary: LazyDiffSummary | None = None
    descriptor_diff: str | None = None
    substitutions: dict | None = None
    llm_model: str | None = None
    max_retries: int = DEFAULT_N_MAX_RETRIES
    # GitHub repository of the pipeline as "owner/name", for links to its changes
    github_repo: str | None = None
    # "releases" if the pipeline publishes GitHub releases, "tags" if only tags
    version_source: str | None = None
    file_outcomes: list[FileOutcome] = field(default_factory=list)
    # invocation JSON Schemas already generated, keyed by descriptor path
    invocation_schemas: dict[Path, str] = field(default_factory=dict)
    pipeline_tools_command: str = PIPELINE_TOOLS_COMMAND
    pipeline_tools: PipelineToolsResult | None = None


def _get_llm_config_from_env() -> LLMConfig:
    """Get the LLM configuration from environment variables."""
    api_key = os.getenv(ENV_LLM_API_KEY, "")
    model = os.getenv(ENV_LLM_MODEL, "")
    base_url = os.getenv(ENV_LLM_BASE_URL, "")
    missing = [
        env_var
        for env_var, value in [
            (ENV_LLM_API_KEY, api_key),
            (ENV_LLM_MODEL, model),
            (ENV_LLM_BASE_URL, base_url),
        ]
        if not value
    ]
    if missing:
        raise RuntimeError(
            f"Missing required environment variables: {', '.join(missing)}."
        )
    return LLMConfig(api_key=api_key, model=model, base_url=base_url)


def _call_llm(
    llm_config: LLMConfig, system_prompt: str, user_prompt: str, temperature: float = 0
) -> str:
    """Call an OpenAI-compatible chat completions API and return the text.

    Returns an empty string if the response has no content.
    """
    logger.debug(f"[_call_llm] {user_prompt=!r}")
    url = f"{llm_config.base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {llm_config.api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": llm_config.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
    }
    data = json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    RUN_STATS.n_llm_calls += 1
    response_body = _send_request(request)
    try:
        choice = response_body["choices"][0]
        content = choice["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise RuntimeError(f"Unexpected LLM response: {response_body}") from error
    if not content:
        # returned as text so the caller's validation fails and asks again
        logger.warning(
            "LLM returned an empty response "
            f"(finish reason: {choice.get('finish_reason')})."
        )
        return ""
    return content


def _retry_delay(attempt: int, error: urllib.error.URLError | TimeoutError) -> int:
    """Return the seconds to wait before retrying after a failed ``attempt``.

    Uses the Retry-After header of ``error`` if it has one in seconds.
    """
    retry_after = None
    if isinstance(error, urllib.error.HTTPError):
        retry_after = error.headers.get("Retry-After")
    if retry_after and retry_after.isdigit():
        return int(retry_after)
    return LLM_RETRY_DELAY_SECONDS * 2**attempt


def _send_request(request: urllib.request.Request) -> Any:
    """Send ``request`` and return the parsed JSON response.

    Rate limits, server errors, timeouts and connection errors are retried up to
    LLM_MAX_REQUEST_ATTEMPTS times in total. Raises RuntimeError if all attempts
    fail or the error cannot be retried.
    """
    last_error: urllib.error.URLError | TimeoutError
    message: str
    for attempt in range(LLM_MAX_REQUEST_ATTEMPTS):
        start_time = time.monotonic()
        try:
            with urllib.request.urlopen(
                request, timeout=LLM_TIMEOUT_SECONDS
            ) as response:
                return json5.loads(response.read().decode())
        except urllib.error.HTTPError as error:
            message = f"HTTP {error.code}: {error.read().decode()}"
            if error.code not in RETRYABLE_HTTP_CODES:
                raise RuntimeError(f"LLM request failed with {message}") from error
            last_error = error
        except (urllib.error.URLError, TimeoutError) as error:
            # HTTPError is a URLError, so it must be caught first
            message = str(getattr(error, "reason", error))
            last_error = error
        finally:
            elapsed = time.monotonic() - start_time
            RUN_STATS.llm_seconds += elapsed
            logger.info(f"LLM request took {elapsed:.0f} seconds.")
        if attempt == LLM_MAX_REQUEST_ATTEMPTS - 1:
            break
        delay = _retry_delay(attempt, last_error)
        RUN_STATS.n_request_retries += 1
        logger.warning(
            f"LLM request failed ({message}). Retrying in {delay} seconds "
            f"(request {attempt + 1} of {LLM_MAX_REQUEST_ATTEMPTS})."
        )
        time.sleep(delay)
    raise RuntimeError(
        f"LLM request failed after {LLM_MAX_REQUEST_ATTEMPTS} attempts: {message}"
    ) from last_error


def _read_config_data(config_dir: str | Path) -> dict[str, Any]:
    """Read the pipeline config.json in ``config_dir`` as a dict."""
    config_path = Path(config_dir) / CONFIG_FILENAME
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found at {config_path}.")
    return json5.loads(config_path.read_text())


def _parse_config(data: dict[str, Any]) -> BasePipelineConfig:
    """Validate config ``data`` with the Nipoppy model for its pipeline type."""
    config = BasePipelineConfig(**data)
    return PIPELINE_TYPE_TO_CLASS[config.PIPELINE_TYPE](**data)


def _read_config(config_dir: str | Path) -> BasePipelineConfig:
    """Read and validate the pipeline config.json in ``config_dir``."""
    return _parse_config(_read_config_data(config_dir))


def _file_key(step_name: str, role: str) -> str:
    """Build a unique key for a step config file."""
    return f"{step_name}:{role}"


def _enumerate_step_files(
    config: BasePipelineConfig, config_dir: str | Path
) -> dict[str, FileEntry]:
    """Return the step files named in ``config``, keyed by step name and role.

    The files are not required to exist in ``config_dir``.
    """
    files = {}
    for step in config.STEPS:
        step_name = step.NAME
        descriptor_path = None
        if step.DESCRIPTOR_FILE is not None:
            descriptor_path = Path(config_dir) / str(step.DESCRIPTOR_FILE)
        for role in [*STEP_FILE_KEYS, PYBIDS_IGNORE_FILE_KEY]:
            file_name = getattr(step, role, None)
            if file_name is None:
                continue
            file_path = Path(config_dir) / str(file_name)
            files[_file_key(step_name, role)] = FileEntry(
                role=role,
                path=file_path,
                step_name=step_name,
                descriptor_path=descriptor_path,
            )
    return files


def _read_descriptor_path(
    config: BasePipelineConfig, config_dir: str | Path
) -> Path | None:
    """Return the path of the first descriptor file in ``config``, or None."""
    for step in config.STEPS:
        file_name = getattr(step, "DESCRIPTOR_FILE", None)
        if file_name is not None:
            return Path(config_dir) / str(file_name)
    return None


def _normalized_json_lines(path: Path) -> list[str]:
    """Return the JSON in ``path`` with sorted keys and fixed indentation, as lines."""
    return json.dumps(
        json5.loads(path.read_text()), indent=2, sort_keys=True
    ).splitlines()


def _descriptor_diff(
    reference_dir: Path,
    reference_config: BasePipelineConfig,
    config_dir: Path,
    config: BasePipelineConfig,
) -> str | None:
    """Build a unified diff of the pipeline descriptors between versions.

    Returns None if either config has no descriptor file.
    """
    reference_path = _read_descriptor_path(reference_config, reference_dir)
    new_path = _read_descriptor_path(config, config_dir)
    if reference_path is None or new_path is None:
        return None
    return "\n".join(
        difflib.unified_diff(
            _normalized_json_lines(reference_path),
            _normalized_json_lines(new_path),
            fromfile=str(reference_path),
            tofile=str(new_path),
            lineterm="",
        )
    )


def _read_diff_file(diff_path: str | Path | None) -> str | None:
    """Read the diff text from a file, if provided."""
    if diff_path is None:
        return None
    return Path(diff_path).read_text()


def _read_substitutions_reference(path: str | Path | None = None) -> dict[str, Any]:
    """Read the substitutions reference JSON file."""
    if path is None:
        path = DEFAULT_SUBSTITUTIONS_REFERENCE
    return json5.loads(Path(path).read_text())


def _build_context(
    config_dir: str | Path,
    reference_dir: str | Path,
    diff_path: str | Path | None = None,
) -> Context:
    """Build the prompt context from reference configs and pipeline metadata."""
    config_dir = Path(config_dir)
    reference_dir = Path(reference_dir)
    starting_config = _read_config_data(config_dir)
    config = _parse_config(starting_config)
    reference_config_data = _read_config_data(reference_dir)
    reference_config = _parse_config(reference_config_data)
    descriptor_diff = _descriptor_diff(
        reference_dir, reference_config, config_dir, config
    )
    return Context(
        pipeline_name=config.NAME,
        pipeline_version=config.VERSION,
        pipeline_type=config.PIPELINE_TYPE.value,
        new_config_dir=config_dir,
        new_variables=config.VARIABLES,
        new_files=_enumerate_step_files(config, config_dir),
        reference_version=reference_config.VERSION,
        reference_config_dir=reference_dir,
        reference_files=_enumerate_step_files(reference_config, reference_dir),
        reference_config_data=reference_config_data,
        starting_config=starting_config,
        diff=_read_diff_file(diff_path),
        descriptor_diff=descriptor_diff,
    )


def _build_cli_summary_prompt(context: Context) -> str:
    """Build the LLM prompt to summarize CLI changes from the descriptor diff."""
    return (
        f"Here is the diff between the reference version {context.reference_version} "
        f"and the current version {context.pipeline_version} of the pipeline's "
        "Boutiques descriptor:\n"
        f"{context.descriptor_diff}\n\n"
        "List the command-line arguments that were added, removed or renamed, or "
        "whose default or allowed values changed. Write one short line per "
        "argument, e.g. '- added --example-option (choices: a, b)'. "
        "Ignore changes to descriptions and documentation links. "
        'Produce a JSON response with key "cli", whose value is a string. '
        "If there are no relevant changes, report 'No changes'."
    )


def _build_output_files_summary_prompt(context: Context) -> str:
    """Build the LLM prompt to summarize output changes from the source diff."""
    return (
        f"Here is the diff between the reference version {context.reference_version} "
        f"and the current version {context.pipeline_version} of the pipeline's source "
        "code:\n"
        f"{context.diff}\n\n"
        "List the changes in this diff to the paths of the output files the pipeline "
        "writes: files that are added, removed, renamed or moved. Write one short "
        "line per change with the path patterns relative to the output directory, "
        "e.g. '- renamed: sub-<label>/sub-<label>_qc.json -> "
        "sub-<label>/sub-<label>_desc-qc.json'. "
        "Do not describe workflows, options or other code changes. "
        'Produce a JSON response with key "output_files", whose value is a string. '
        "If no output paths changed, report 'No changes'."
    )


def _parse_summary_section(response_text: str, key: str) -> str | list[str]:
    """Parse an LLM response, returning the section string or a list of issues."""
    try:
        data = json5.loads(response_text)
    except ValueError as error:
        return [f"Not valid JSON ({error})."]
    if not isinstance(data, dict):
        return ["JSON response must be an object."]
    if key not in data:
        return [f"JSON object must contain the key {key!r}."]
    if not isinstance(data[key], str):
        return [f"Summary value for '{key}' must be a string."]
    return data[key]


def _build_retry_prompt(
    user_prompt: str, response_text: str, issues: Sequence[str]
) -> str:
    """Add the previous ``response_text`` and its ``issues`` to ``user_prompt``."""
    feedback = "\n".join(f"- {issue}" for issue in issues)
    return (
        f"{user_prompt}\n\n"
        "Your previous attempt was not valid. It produced this:\n"
        f"{response_text or '(empty response)'}\n\n"
        "Fix these issues and provide the full corrected content:\n"
        f"{feedback}"
    )


def _summarize_section(
    llm_config: LLMConfig, user_prompt: str, key: str, max_retries: int
) -> str:
    """Summarize one aspect of the diff using the LLM, retrying on failure."""
    label = f"{DIFF_SUMMARY_LABELS.get(key, key)} summary"
    n_attempts = max_retries + 1
    retry_prompt = user_prompt
    for attempt in range(n_attempts):
        logger.info(
            f"Requesting the {label} from the LLM "
            f"(attempt {attempt + 1} of {n_attempts})."
        )
        response_text = _call_llm(llm_config, SYSTEM_PROMPT, retry_prompt)
        summary_section = _parse_summary_section(response_text, key)
        if isinstance(summary_section, str):
            return summary_section
        logger.warning(
            f"The {label} has issues (attempt {attempt + 1} of {n_attempts}):\n"
            f"{_format_issues(summary_section)}"
        )
        retry_prompt = _build_retry_prompt(user_prompt, response_text, summary_section)
    raise RuntimeError(
        f"Failed to summarize the {key} diff after {max_retries + 1} attempts."
    )


def _validate_file(entry: FileEntry) -> list[str]:
    """Check that a single curated file is JSON5 without leftover placeholders.

    Returns a list of issues. nipoppy-pipeline-tools checks the contents once
    every file is curated.
    """
    issues = []
    content = entry.path.read_text()
    try:
        json5.loads(content)
    except ValueError as exception:
        issues.append(f"File is not valid JSON: {entry.path} ({exception})")
        return issues
    if entry.role == "INVOCATION_FILE" and INVOCATION_PLACEHOLDER_PATTERN.search(
        content
    ):
        issues.append(f"Invocation file contains unfilled placeholders: {entry.path}")
    if entry.role == "TRACKER_CONFIG_FILE" and TRACKER_PLACEHOLDER_MARKER in content:
        issues.append(
            f"Tracker config file contains unfilled example placeholders: {entry.path}"
        )
    return issues


def _format_diff_summary(
    summary: LazyDiffSummary, sections: Sequence[str] | None = None
) -> str | None:
    """Format selected sections of a diff summary for a prompt."""
    if sections is None:
        sections = DIFF_SUMMARY_KEYS
    if len(sections) == 0:
        return None
    section_labels = {
        "cli": "CLI",
        "output_files": "Output files",
    }
    parts = ["Here is the summary of the differences between the versions:"]
    for key in sections:
        parts.append(f"- {section_labels[key]}: {getattr(summary, key)}")
    parts.append(
        "Use this summary to determine whether the new content should differ from "
        "the reference file. If no relevant changes are present, the new content "
        "should be identical to the reference file."
    )
    return "\n".join(parts)


def _substitutions_section(context: Context, role: str) -> str | None:
    """Format the substitutions relevant to a file role for a prompt."""
    if context.substitutions is None:
        return None
    section_names = list(SUBSTITUTIONS_SECTIONS_BY_ROLE.get(role, ()))
    if role == "INVOCATION_FILE":
        section_names.append(
            PIPELINE_TYPE_SUBSTITUTIONS_SECTIONS[context.pipeline_type]
        )
    if not section_names:
        return None
    sections = context.substitutions["sections"]
    missing = [name for name in section_names if name not in sections]
    if missing:
        raise ValueError(
            f"Substitutions reference is missing section(s): {', '.join(missing)}."
        )
    bullets = [bullet for name in section_names for bullet in sections[name]]
    return "Available Nipoppy substitutions:\n" + "\n".join(
        f"- {bullet}" for bullet in bullets
    )


def _invocation_schema(descriptor_path: Path) -> str:
    """Return the invocation JSON Schema of a Boutiques descriptor, as JSON text.

    Runs ``bosh invocation -w`` on a copy of the descriptor, which writes the
    schema into the copy.
    """
    error_prefix = f"Cannot generate the invocation schema for {descriptor_path}"
    with tempfile.TemporaryDirectory() as tmp_dir:
        copy_path = Path(tmp_dir) / descriptor_path.name
        shutil.copyfile(descriptor_path, copy_path)
        try:
            process = subprocess.run(
                ["bosh", "invocation", str(copy_path), "-w"],
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exception:
            raise RuntimeError(f"{error_prefix}: bosh is not installed.") from exception
        if process.returncode != 0:
            raise RuntimeError(
                f"{error_prefix}: bosh invocation exited with code "
                f"{process.returncode}:\n{process.stderr.strip()}"
            )
        try:
            schema = json.loads(copy_path.read_text())["invocation-schema"]
        except (ValueError, KeyError) as exception:
            raise RuntimeError(
                f"{error_prefix}: bosh invocation did not write an "
                f"'invocation-schema' field ({exception!r})."
            ) from exception
    return json.dumps(schema, indent=2)


def _get_invocation_schema(context: Context, descriptor_path: Path) -> str:
    """Return the invocation schema for ``descriptor_path``."""
    if descriptor_path not in context.invocation_schemas:
        context.invocation_schemas[descriptor_path] = _invocation_schema(
            descriptor_path
        )
    return context.invocation_schemas[descriptor_path]


def _build_curation_prompt(context: Context, entry: FileEntry) -> str:
    """Build the LLM prompt to curate a single config file."""
    if entry.role == "CONFIG_FILE":
        preamble = (
            "Produce the complete content of the main pipeline configuration file."
        )
        reference_path = context.reference_config_dir / CONFIG_FILENAME
    else:
        preamble = (
            f"Produce the complete content of the {entry.role} for the "
            f"'{context.pipeline_name}' pipeline, version "
            f"{context.pipeline_version}, step {entry.step_name}."
        )
        reference_path = context.reference_files[
            _file_key(entry.step_name, entry.role)
        ].path
    sections = [
        preamble,
        (
            "Here is the current content of the file whose content should be replaced:"
            f"\n{entry.path.read_text()}"
        ),
        "Preserve top-level comments in this file. Add new comments as needed.",
        ROLE_GUIDANCE[entry.role],
    ]
    if entry.role == "INVOCATION_FILE":
        if entry.descriptor_path is None:
            raise ValueError(
                f"Step {entry.step_name} has an invocation file but no descriptor."
            )
        sections.append(
            "Here is the JSON Schema that the invocation must satisfy:\n"
            f"{_get_invocation_schema(context, entry.descriptor_path)}"
        )
    sections.append(
        "Here is the reference file from a previous version "
        f"to follow:\n{reference_path.read_text()}"
    )
    sections_for_role = DIFF_SUMMARY_SECTIONS_BY_ROLE.get(entry.role)
    if sections_for_role:
        if context.diff_summary is None:
            raise ValueError(
                "Diff summary is required when a reference file is present."
            )
        formatted_diff_summary = _format_diff_summary(
            context.diff_summary, sections_for_role
        )
        if formatted_diff_summary is not None:
            sections.append(formatted_diff_summary)
    if entry.role != "CONFIG_FILE" and context.new_variables:
        variable_list = "\n".join(
            f"- {name}: {description}"
            for name, description in context.new_variables.items()
        )
        sections.append(
            f"Reserved variables defined in {CONFIG_FILENAME} "
            "(usable as [[VARIABLE]]):\n"
            f"{variable_list}"
        )
    substitutions_text = _substitutions_section(context, entry.role)
    if substitutions_text is not None:
        sections.append(substitutions_text)
    return "\n\n".join(sections)


def _validate_config_file(context: Context) -> list[str]:
    """Check the curated config.json and return a list of issues."""
    config_path = context.new_config_dir / CONFIG_FILENAME
    try:
        content = config_path.read_text()
    except FileNotFoundError:
        return [f"File not found: {config_path}"]
    try:
        data = json5.loads(content)
    except ValueError as error:
        return [f"File is not valid JSON: {config_path} ({error})"]
    try:
        _parse_config(data)
    except Exception as error:
        return [f"Config file is invalid: {config_path} ({error})"]
    issues = [
        f"Config field '{field}' must remain unchanged."
        for field in IMMUTABLE_CONFIG_FIELDS
        if data.get(field) != context.starting_config.get(field)
    ]
    issues.extend(
        _validate_steps(
            context,
            data.get("STEPS", []),
            context.reference_config_data.get("STEPS", []),
        )
    )
    return issues


def _validate_steps(
    context: Context, steps: list[dict[str, Any]], reference_steps: list[dict[str, Any]]
) -> list[str]:
    """Check the curated ``steps`` against ``reference_steps`` and the starting config.

    Returns a list of issues.
    """
    if len(steps) != len(reference_steps):
        return [
            f"Config field 'STEPS' is missing or has {len(steps)} elements, "
            f"but the reference config has {len(reference_steps)} elements."
        ]
    starting_steps = context.starting_config.get("STEPS", [])
    issues = []
    for i_step, (step, reference_step) in enumerate(zip(steps, reference_steps)):
        label = f"STEPS[{i_step}]"
        if step.get("NAME") != reference_step.get("NAME"):
            issues.append(
                f"{label}.NAME must be {reference_step.get('NAME')!r} like in the "
                f"reference config, got {step.get('NAME')!r}."
            )
        issues.extend(_validate_step_descriptor(context, step, label))
        issues.extend(_validate_step_files(step, reference_step, label))
        # Steps beyond the starting config only have the reference to compare with.
        starting_step = starting_steps[i_step] if i_step < len(starting_steps) else None
        issues.extend(_validate_step_fields(step, reference_step, starting_step, label))
    return issues


def _is_descriptor(path: Path) -> bool:
    """Return True if ``path`` is a valid Boutiques descriptor."""
    process = subprocess.run(["bosh", "validate", str(path)], capture_output=True)
    return process.returncode == 0


def _validate_step_descriptor(
    context: Context, step: dict[str, Any], label: str
) -> list[str]:
    """Check that the step's DESCRIPTOR_FILE names a valid descriptor file.

    The file must be in the new config directory. Returns a list of issues.
    """
    # The descriptor is not curated, so it must point to an existing file.
    descriptor_file = step.get("DESCRIPTOR_FILE")
    if descriptor_file is None:
        return []
    descriptor_path = context.new_config_dir / descriptor_file
    if (
        Path(descriptor_file).name == descriptor_file
        and descriptor_path.is_file()
        and _is_descriptor(descriptor_path)
    ):
        return []
    candidates = sorted(
        path.name
        for path in context.new_config_dir.glob("*.json")
        if _is_descriptor(path)
    )
    return [
        f"{label}.DESCRIPTOR_FILE must be the name of one of these descriptor files: "
        f"{candidates}, got {descriptor_file!r}."
    ]


def _validate_step_files(
    step: dict[str, Any], reference_step: dict[str, Any], label: str
) -> list[str]:
    """Check the step's curated file names against ``reference_step``.

    Each file must be set if and only if the reference sets it, be a file name
    without a directory, keep the reference base name and use the curated file
    extension. Returns a list of issues.
    """
    issues = []
    for key in STEP_FILE_KEYS:
        file_name = step.get(key)
        reference_file_name = reference_step.get(key)
        if (file_name is None) != (reference_file_name is None):
            expected = "unset" if reference_file_name is None else "set"
            issues.append(
                f"{label}.{key} must be {expected} like in the reference config."
            )
            continue
        if file_name is None or reference_file_name is None:
            continue
        if Path(file_name).name != file_name:
            issues.append(
                f"{label}.{key} must be a file name without a directory, "
                f"got {file_name!r}."
            )
            continue
        reference_stem = Path(reference_file_name).stem
        if Path(file_name).stem != reference_stem:
            issues.append(
                f"{label}.{key}: expected base name {reference_stem!r} like in "
                f"the reference config, got {file_name!r}."
            )
        if Path(file_name).suffix != STEP_FILE_EXTENSION:
            issues.append(
                f"{label}.{key} must have a {STEP_FILE_EXTENSION} extension, "
                f"got {file_name!r}."
            )
    return issues


def _validate_step_fields(
    step: dict[str, Any],
    reference_step: dict[str, Any],
    starting_step: dict[str, Any] | None,
    label: str,
) -> list[str]:
    """Check the step's non-file fields against the reference and starting steps.

    A field must have the reference value if the reference sets it, and otherwise
    the starting value. If ``starting_step`` is None, only fields set in the
    reference are checked. Returns a list of issues.
    """
    checked_keys = {"NAME", "DESCRIPTOR_FILE", *STEP_FILE_KEYS}
    all_keys = step.keys() | reference_step.keys() | (starting_step or {}).keys()
    issues = []
    for key in sorted(all_keys - checked_keys):
        if key in reference_step:
            expected_value = reference_step[key]
        elif starting_step is not None:
            expected_value = starting_step.get(key)
        else:
            continue
        if step.get(key) != expected_value:
            issues.append(
                f"{label}.{key} must be {expected_value!r}, got {step.get(key)!r}."
            )
    return issues


def _count(n: int, noun: str) -> str:
    """Format ``n`` with ``noun`` in the singular or plural, e.g. "2 attempts"."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _format_issues(issues: Sequence[str]) -> str:
    """Format ``issues`` as an indented list, one issue per line."""
    return "\n".join(f"  - {issue}" for issue in issues)


@contextmanager
def _log_group(title: str) -> Iterator[None]:
    """Fold the log lines written inside this block in the GitHub Actions log."""
    in_actions = os.getenv("GITHUB_ACTIONS") == "true"
    if in_actions:
        # workflow commands must start the line, so they bypass the log format
        print(f"::group::{title}", file=sys.stderr, flush=True)
    try:
        yield
    finally:
        if in_actions:
            print("::endgroup::", file=sys.stderr, flush=True)


def _copy_reference_file(context: Context, entry: FileEntry) -> None:
    """Copy the reference version of ``entry`` to ``entry.path``."""
    reference_entry = context.reference_files[_file_key(entry.step_name, entry.role)]
    entry.path.parent.mkdir(parents=True, exist_ok=True)
    entry.path.write_text(reference_entry.path.read_text())


def _curate_file(
    llm_config: LLMConfig,
    path: Path,
    build_prompt: Callable[[], str],
    validate: Callable[[], list[str]],
    max_retries: int,
) -> tuple[bool, int]:
    """Curate a single file using the LLM, retrying on validation failures.

    Returns whether the file passed validation and the number of LLM attempts.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    n_attempts = max_retries + 1
    user_prompt = build_prompt()
    retry_prompt = user_prompt
    for attempt in range(n_attempts):
        logger.info(
            f"Requesting {path.name} from the LLM "
            f"(attempt {attempt + 1} of {n_attempts})."
        )
        response_text = _call_llm(llm_config, SYSTEM_PROMPT, retry_prompt)
        path.write_text(response_text)
        issues = validate()
        if not issues:
            logger.info(f"Curated {path.name} in {_count(attempt + 1, 'attempt')}.")
            return True, attempt + 1
        logger.warning(
            f"{path.name} has issues (attempt {attempt + 1} of {n_attempts}):\n"
            f"{_format_issues(issues)}"
        )
        retry_prompt = _build_retry_prompt(user_prompt, response_text, issues)
    logger.error(f"Failed to curate {path.name} after {n_attempts} attempts.")
    return False, n_attempts


def _curate_config_file(
    llm_config: LLMConfig, context: Context, max_retries: int
) -> None:
    """Curate the pipeline config.json using the LLM, retrying on failure.

    Raises RuntimeError if the config is still invalid after all retries.
    """
    config_path = context.new_config_dir / CONFIG_FILENAME
    title = f"{CONFIG_FILENAME} ({ROLE_LABELS['CONFIG_FILE']})"
    with _log_group(title):
        logger.info(f"Curating {title}.")
        passed, n_attempts = _curate_file(
            llm_config,
            config_path,
            lambda: _build_curation_prompt(
                context,
                FileEntry(role="CONFIG_FILE", path=config_path, step_name=""),
            ),
            lambda: _validate_config_file(context),
            max_retries,
        )
    context.file_outcomes.append(
        FileOutcome(
            path=config_path,
            role="CONFIG_FILE",
            step_name="",
            action="curated",
            reference_path=context.reference_config_dir / CONFIG_FILENAME,
            n_attempts=n_attempts,
            passed=passed,
        )
    )
    if not passed:
        # the step files are matched to the reference using this config
        raise RuntimeError(
            f"Failed to curate {config_path}, so the step files were not curated."
        )


def _refresh_context_from_config(context: Context) -> None:
    """Refresh context metadata from the curated config.json."""
    config = _read_config(context.new_config_dir)
    context.new_variables = config.VARIABLES
    context.new_files = _enumerate_step_files(config, context.new_config_dir)


def _curate_config_files(
    llm_config: LLMConfig, context: Context, max_retries: int
) -> None:
    """Curate the step config files using the LLM, retrying on validation failures."""
    for entry in context.new_files.values():
        outcome = FileOutcome(
            path=entry.path,
            role=entry.role,
            step_name=entry.step_name,
            action="curated",
            reference_path=context.reference_files[
                _file_key(entry.step_name, entry.role)
            ].path,
        )
        context.file_outcomes.append(outcome)
        title = (
            f"{entry.path.name} ({ROLE_LABELS.get(entry.role, entry.role)}, "
            f"step {entry.step_name})"
        )
        if entry.role in COPIED_STEP_FILE_KEYS:
            _copy_reference_file(context, entry)
            outcome.action = "copied from reference"
            logger.info(f"Copied {title} from the reference.")
            continue
        with _log_group(title):
            # if a file is missing from the starting config, copy the reference
            if not entry.path.exists():
                _copy_reference_file(context, entry)
                outcome.action = "created from reference, then curated"
                logger.info(
                    f"{entry.path.name} is not in the starting config, so curating "
                    "a copy of the reference version."
                )
            logger.info(f"Curating {title}.")
            outcome.passed, outcome.n_attempts = _curate_file(
                llm_config,
                entry.path,
                lambda: _build_curation_prompt(context, entry),
                lambda: _validate_file(entry),
                max_retries,
            )


def _remove_unused_files(
    starting_files: dict[str, FileEntry], files: dict[str, FileEntry]
) -> list[FileEntry]:
    """Delete the paths of ``starting_files`` that are not used in ``files``.

    Returns the entries of the deleted files.
    """
    used_paths = {entry.path for entry in files.values()}
    removed = []
    for entry in starting_files.values():
        if entry.path not in used_paths and entry.path.exists():
            entry.path.unlink()
            removed.append(entry)
            logger.info(f"Removed {entry.path.name}: not used by the curated config.")
    return removed


def _validate_output(context: Context) -> list[str]:
    """Validate the curated config directory and return a list of issues.

    The errors of the last nipoppy-pipeline-tools run, if any, are included.
    """
    issues = _validate_config_file(context)
    for entry in context.new_files.values():
        issues.extend(_validate_file(entry))
    if context.pipeline_tools is not None:
        issues.extend(_format_finding(f) for f in context.pipeline_tools.errors)
    return issues


def _pipeline_tools_executable() -> str:
    """Return the nipoppy-pipeline-tools command next to the Python interpreter.

    Otherwise returns the command name, to be found on PATH.
    """
    candidate = Path(sys.executable).parent / PIPELINE_TOOLS_COMMAND
    return str(candidate) if candidate.exists() else PIPELINE_TOOLS_COMMAND


def _run_pipeline_tools(context: Context) -> PipelineToolsResult:
    """Check the curated config with ``nipoppy-pipeline-tools check``.

    Its blocking findings are errors and its other warnings are warnings. If the
    command can't run the checks, the result has one error with its output.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        report_path = Path(tmp_dir) / "report.json"
        process = subprocess.run(
            [
                context.pipeline_tools_command,
                "check",
                str(context.new_config_dir),
                "--tiers",
                PIPELINE_TOOLS_TIERS,
                "--repo-root",
                str(REPO_ROOT),
                "--reference",
                str(context.reference_config_dir),
                "--report",
                str(report_path),
            ],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        # exit code 1 means that checks failed, which the report lists
        if process.returncode not in (0, 1) or not report_path.is_file():
            output = (process.stdout + process.stderr).strip().splitlines()
            tail = "\n".join(output[-PIPELINE_TOOLS_ERROR_LINES:]) or "no output"
            message = (
                f"{PIPELINE_TOOLS_COMMAND} couldn't run the checks "
                f"(exit code {process.returncode}):\n{tail}"
            )
            return PipelineToolsResult(errors=[ToolFinding("setup", message)])
        report = json.loads(report_path.read_text())
    result = PipelineToolsResult()
    for pipeline in report["pipelines"]:
        for tier in pipeline["tiers"].values():
            for finding in tier["findings"]:
                tool_finding = ToolFinding(
                    finding["check_id"], finding["message"], finding.get("file")
                )
                if finding["blocking"]:
                    result.errors.append(tool_finding)
                elif (
                    finding["severity"] == "warning"
                    and finding["check_id"] != PIPELINE_TOOLS_COMMAND_DIFF_CHECK
                ):
                    result.warnings.append(tool_finding)
            result.command_diff.update(tier["extras"].get("command_diff", {}))
    return result


def _format_finding(finding: ToolFinding) -> str:
    """Format ``finding`` as one issue, with the file it is about, if any."""
    where = f" in {finding.file}" if finding.file else ""
    return f"{finding.check_id}{where}: {finding.message}"


def _files_with_errors(
    context: Context, result: PipelineToolsResult
) -> dict[str, list[str]]:
    """Return the curated step files that ``result`` has errors for.

    Maps keys of ``context.new_files`` to the formatted errors of that file.
    """
    keys_by_name = {
        entry.path.name: key
        for key, entry in context.new_files.items()
        if entry.role in CURATED_STEP_FILE_KEYS
    }
    files: dict[str, list[str]] = {}
    for finding in result.errors:
        key = keys_by_name.get(finding.file or "")
        if key is not None:
            files.setdefault(key, []).append(_format_finding(finding))
    return files


def _check_and_fix_with_pipeline_tools(
    llm_config: LLMConfig, context: Context, max_retries: int
) -> None:
    """Check the curated config with nipoppy-pipeline-tools and fix what it reports.

    Each round asks the LLM once for every curated step file that has errors,
    with the errors as feedback, then checks again. Stops when no curated file
    has errors or after ``max_retries`` rounds. The last result is stored in
    ``context.pipeline_tools``.
    """
    outcomes = {outcome.path: outcome for outcome in context.file_outcomes}
    with _log_group(f"{PIPELINE_TOOLS_COMMAND} checks"):
        logger.info(f"Checking the curated config with {PIPELINE_TOOLS_COMMAND}.")
        result = _run_pipeline_tools(context)
        for i_round in range(max_retries):
            files = _files_with_errors(context, result)
            if not files:
                break
            for key, issues in files.items():
                entry = context.new_files[key]
                logger.warning(
                    f"{entry.path.name} has issues (check {i_round + 1}):\n"
                    f"{_format_issues(issues)}"
                )
                prompt = _build_retry_prompt(
                    _build_curation_prompt(context, entry),
                    entry.path.read_text(),
                    issues,
                )
                entry.path.write_text(_call_llm(llm_config, SYSTEM_PROMPT, prompt))
                if entry.path in outcomes:
                    outcomes[entry.path].n_attempts += 1
            result = _run_pipeline_tools(context)
    still_failing = {
        context.new_files[key].path for key in _files_with_errors(context, result)
    }
    for path, outcome in outcomes.items():
        if outcome.passed and path in still_failing:
            outcome.passed = False
    context.pipeline_tools = result


def _format_duration(seconds: float) -> str:
    """Format ``seconds`` as minutes and seconds, e.g. "3 min 05 s"."""
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} min {seconds:02d} s"


def _file_diff(path: Path, reference_path: Path, context: Context) -> str:
    """Return the unified diff from ``reference_path`` to ``path``.

    Returns an empty string if the contents are the same.
    """
    return "\n".join(
        difflib.unified_diff(
            reference_path.read_text().splitlines(),
            path.read_text().splitlines(),
            fromfile=f"{context.reference_version}/{reference_path.name}",
            tofile=f"{context.pipeline_version}/{path.name}",
            lineterm="",
        )
    )


def _format_diff_block(name: str, diff: str, max_chars: int) -> str:
    """Format ``diff`` as a collapsible Markdown block.

    Diffs longer than ``max_chars`` characters are cut off.
    """
    if len(diff) > max_chars:
        diff = diff[:max_chars] + "\n... (diff cut off, too long)"
    return f"<details><summary>{name}</summary>\n\n```diff\n{diff}\n```\n</details>"


def _format_line_changes(diff: str | None) -> str:
    """Summarize ``diff`` as added and removed line counts, e.g. "+3 / -1".

    Returns "identical" for an empty diff and an empty string for None.
    """
    if diff is None:
        return ""
    if not diff:
        return "identical"
    lines = diff.splitlines()
    n_added = sum(1 for line in lines if line[:1] == "+" and line[:3] != "+++")
    n_removed = sum(1 for line in lines if line[:1] == "-" and line[:3] != "---")
    return f"+{n_added} / -{n_removed}"


def _format_upstream_changes(context: Context) -> str:
    """Format the LLM summaries of the changes between pipeline versions."""
    intro = (
        "Summarized by the LLM from the descriptor and source code diffs, not checked."
    )
    if context.github_repo is not None:
        url = f"https://github.com/{context.github_repo}"
        compare_url = (
            f"{url}/compare/{context.reference_version}...{context.pipeline_version}"
        )
        if context.version_source == "releases":
            release_url = f"{url}/releases/tag/{context.pipeline_version}"
            intro += (
                f" See the [release notes]({release_url})"
                f" and [all changes]({compare_url})."
            )
        else:
            # tagged versions may have no release page
            intro += f" See [all changes]({compare_url})."
    computed = context.diff_summary.computed_sections() if context.diff_summary else {}
    not_computed = "_not computed_"
    return "\n\n".join(
        [
            "### Upstream changes",
            intro,
            "#### Command line",
            computed.get("cli") or not_computed,
            "<details><summary>Output files</summary>",
            computed.get("output_files") or not_computed,
            "</details>",
        ]
    )


def _format_files_table(context: Context, diffs: dict[Path, str]) -> str:
    """Format a table of what the run did with each file.

    ``diffs`` maps file paths to their diff against the reference version. The
    step column is left out if there is only one step.
    """
    rows = []
    for outcome in context.file_outcomes:
        attempts = str(outcome.n_attempts) if outcome.n_attempts else ""
        if outcome.passed is False:
            attempts += " (failed)"
        rows.append(
            [
                outcome.path.name,
                outcome.step_name,
                ROLE_LABELS.get(outcome.role, outcome.role),
                outcome.action,
                _format_line_changes(diffs.get(outcome.path)),
                attempts,
            ]
        )
    descriptor_paths = [
        entry.descriptor_path
        for entry in context.new_files.values()
        if entry.descriptor_path is not None
    ]
    if descriptor_paths:
        rows.append(
            [
                descriptor_paths[0].name,
                "",
                ROLE_LABELS["DESCRIPTOR_FILE"],
                "generated, not curated",
                _format_line_changes(context.descriptor_diff),
                "",
            ]
        )

    header = ["File", "Step", "Role", "Action", "Changes", "LLM attempts"]
    if len({row[1] for row in rows if row[1]}) <= 1:
        # a single step does not need its own column
        header.pop(1)
        for row in rows:
            row.pop(1)
    lines = [
        "### Files",
        "| " + " | ".join(header) + " |",
        "|" + " --- |" * len(header),
    ]
    for name, *cells in rows:
        lines.append("| " + " | ".join([f"`{name}`", *cells]) + " |")
    return "\n".join(lines)


def _format_run_details() -> str:
    """Format the LLM usage of the run, with a link to the GitHub Actions run."""
    lines = [
        "### Run details",
        "",
        f"- Total time: {_format_duration(time.monotonic() - RUN_STATS.start_time)}",
        f"- LLM calls: {RUN_STATS.n_llm_calls}",
        f"- Time spent on LLM requests: {_format_duration(RUN_STATS.llm_seconds)}",
        f"- Retried API requests: {RUN_STATS.n_request_retries}",
    ]
    run_variables = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    if all(os.getenv(name) for name in run_variables):
        server_url, repository, run_id = (os.environ[name] for name in run_variables)
        lines.append(
            f"- [Workflow run]({server_url}/{repository}/actions/runs/{run_id})"
        )
    return "\n".join(lines)


def _format_pipeline_tools(context: Context) -> str | None:
    """Format the warnings and command-line changes found by nipoppy-pipeline-tools.

    Returns None if it didn't run or found neither.
    """
    result = context.pipeline_tools
    if result is None or not (result.warnings or result.command_diff):
        return None
    parts = [f"### {PIPELINE_TOOLS_COMMAND}"]
    if result.warnings:
        parts.append(
            "Warnings:\n\n"
            + "\n".join(f"- {_format_finding(f)}" for f in result.warnings)
        )
    if result.command_diff:
        diff_lines = []
        for step, diff in result.command_diff.items():
            diff_lines += [f"# {step}", diff]
        parts.append(
            f"Rendered command line compared with {context.reference_version}:\n\n"
            "```diff\n" + "\n".join(diff_lines) + "\n```"
        )
    return "\n\n".join(parts)


def _build_pr_description(context: Context, issues: Sequence[str]) -> str:
    """Build a Markdown PR description of the run.

    ``issues`` are the problems left in the curated config. The description stays
    under PR_DESCRIPTION_MAX_CHARS characters by cutting off long diffs.
    """
    diffs = {}
    for outcome in context.file_outcomes:
        # removed files have no reference path
        if outcome.reference_path is not None and outcome.path.exists():
            diffs[outcome.path] = _file_diff(
                outcome.path, outcome.reference_path, context
            )

    sections = [
        f"## Add {context.pipeline_name} {context.pipeline_version}",
        (
            f"Config files for the {context.pipeline_type} pipeline "
            f"{context.pipeline_name} {context.pipeline_version}, curated by the LLM "
            f"`{context.llm_model}` using version {context.reference_version} as "
            f"the reference, with up to {context.max_retries} retries per file."
        ),
        _format_upstream_changes(context),
        _format_files_table(context, diffs),
    ]

    if issues:
        # paths relative to the output directory are shorter and runner-independent
        prefixes = {
            f"{context.new_config_dir.resolve()}/",
            f"{context.new_config_dir}/",
        }
        for prefix in prefixes:
            issues = [issue.replace(prefix, "") for issue in issues]
        issue_lines = "\n".join(f"- {issue}" for issue in issues)
        sections.append(
            "### Validation\n\n:x: The curated config still has issues:\n\n"
            f"{issue_lines}"
        )
    else:
        sections.append("### Validation\n\n:white_check_mark: All checks passed.")
    pipeline_tools_section = _format_pipeline_tools(context)
    if pipeline_tools_section is not None:
        sections.append(pipeline_tools_section)

    run_details = _format_run_details()
    changed = [(path.name, diff) for path, diff in diffs.items() if diff]
    if changed:
        heading = f"### Config file diffs against {context.reference_version}"
        # room left for the diff blocks, shared equally between them
        overhead = len("\n\n".join([*sections, heading, run_details]))
        overhead += 200 * len(changed)
        max_chars = max((PR_DESCRIPTION_MAX_CHARS - overhead) // len(changed), 0)
        blocks = [_format_diff_block(name, diff, max_chars) for name, diff in changed]
        sections.append("\n\n".join([heading, *blocks]))
    sections.append(run_details)

    return "\n\n".join(sections) + "\n"


def _format_run_summary(context: Context, issues: Sequence[str]) -> str:
    """Summarize the run in one line, with the validation result."""
    n_curated = sum(1 for outcome in context.file_outcomes if outcome.n_attempts)
    n_copied = sum(
        1 for outcome in context.file_outcomes if outcome.action.startswith("copied")
    )
    n_removed = sum(
        1 for outcome in context.file_outcomes if outcome.action == "removed"
    )
    validation = (
        f"validation found {_count(len(issues), 'issue')}"
        if issues
        else "validation passed"
    )
    return (
        f"Finished in {_format_duration(time.monotonic() - RUN_STATS.start_time)} "
        f"with {_count(RUN_STATS.n_llm_calls, 'LLM call')}: {n_curated} files "
        f"curated, {n_copied} copied, {n_removed} removed; {validation}."
    )


def _write_pr_description(
    path: str | Path, context: Context, issues: Sequence[str]
) -> None:
    """Write the PR description of the run to ``path``."""
    Path(path).write_text(_build_pr_description(context, issues))
    logger.info(f"Wrote the PR description to {path}.")


def update_config_with_llm(
    starting_dir: str | Path,
    output_dir: str | Path,
    reference_dir: str | Path,
    diff_path: str | Path,
    max_retries: int = DEFAULT_N_MAX_RETRIES,
    substitutions_reference_path: str | Path | None = None,
    pr_description_path: str | Path | None = None,
    github_repo: str | None = None,
    version_source: str | None = None,
) -> None:
    """Write curated pipeline config files to ``output_dir`` using an LLM.

    The files in ``starting_dir`` are copied to ``output_dir`` and curated there,
    using the curated config in ``reference_dir`` as an example. Raises
    FileExistsError if ``output_dir`` already exists.

    If ``pr_description_path`` is given, a Markdown PR description is written there
    once curation has started, even if it fails. ``github_repo`` ("owner/name") adds
    links to the pipeline's changes to the description, including its release
    notes if ``version_source`` is "releases".
    """
    global RUN_STATS
    llm_config = _get_llm_config_from_env()
    RUN_STATS = RunStats()

    starting_dir = Path(starting_dir)
    output_dir = Path(output_dir)
    if not (starting_dir / CONFIG_FILENAME).is_file():
        raise FileNotFoundError(f"{CONFIG_FILENAME} not found in {starting_dir}.")
    logger.info(f"Found starting directory: {starting_dir}")
    if diff_path is None or not Path(diff_path).is_file():
        raise FileNotFoundError(f"Diff file not found: {diff_path}.")
    if output_dir.exists():
        raise FileExistsError(f"Output directory already exists: {output_dir}.")

    shutil.copytree(starting_dir, output_dir)
    logger.info(f"Copied starting files to output directory: {output_dir}")
    try:
        context = _build_context(output_dir, reference_dir, diff_path)
    except Exception:
        # Nothing was curated yet, so remove the copy to allow a re-run.
        shutil.rmtree(output_dir)
        raise
    context.substitutions = _read_substitutions_reference(substitutions_reference_path)
    context.diff_summary = LazyDiffSummary(llm_config, context, max_retries)
    context.llm_model = llm_config.model
    context.max_retries = max_retries
    context.github_repo = github_repo
    context.version_source = version_source
    context.pipeline_tools_command = _pipeline_tools_executable()
    try:
        _curate_config_file(llm_config, context, max_retries)
        starting_files = context.new_files
        _refresh_context_from_config(context)
        for entry in _remove_unused_files(starting_files, context.new_files):
            context.file_outcomes.append(
                FileOutcome(
                    path=entry.path,
                    role=entry.role,
                    step_name=entry.step_name,
                    action="removed",
                )
            )
        _curate_config_files(llm_config, context, max_retries)
        _check_and_fix_with_pipeline_tools(llm_config, context, max_retries)
        logger.info("Validating the curated config.")
        issues = _validate_output(context)
    except Exception as error:
        if pr_description_path is not None:
            _write_pr_description(
                pr_description_path, context, [f"The run stopped early: {error}"]
            )
        raise
    if pr_description_path is not None:
        _write_pr_description(pr_description_path, context, issues)
    logger.info(_format_run_summary(context, issues))
    if issues:
        raise RuntimeError(
            "Config still has issues after curation:\n"
            f"{_format_issues(issues)}\n"
            f"The curated files were left in {output_dir}."
        )


class _GitHubActionsFormatter(logging.Formatter):
    """Format warning and error log records as GitHub Actions annotations."""

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        if record.levelno >= logging.ERROR:
            command = "error"
        elif record.levelno >= logging.WARNING:
            command = "warning"
        else:
            return message
        # the annotation shows the level and GitHub adds timestamps, so the
        # annotation only has the message and traceback
        annotation = record.getMessage()
        if record.exc_text:
            annotation += f"\n{record.exc_text}"
        # newlines must be escaped so the whole message is in the annotation
        escaped = (
            annotation.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        )
        return f"::{command}::{escaped}"


def _non_negative_int(value: str) -> int:
    """Parse ``value`` as an integer that is 0 or more, for argparse."""
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {number}")
    return number


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Update starting pipeline config files using an LLM. Configure the "
            f"provider via the {ENV_LLM_API_KEY}, {ENV_LLM_MODEL}, "
            f"and {ENV_LLM_BASE_URL} environment variables."
        )
    )
    parser.add_argument(
        "starting_dir",
        type=Path,
        help="Directory with the starting config files. It is not modified.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory to write the curated config files to. It must not exist.",
    )
    parser.add_argument(
        "--reference-dir",
        type=Path,
        required=True,
        help="Directory with the curated config files of a previous version.",
    )
    parser.add_argument(
        "--pr-description-out",
        type=Path,
        help="Path to write a Markdown PR description to.",
    )
    parser.add_argument(
        "--github-repo",
        help=(
            "GitHub repository of the pipeline, e.g. nipreps/fmriprep. Used for "
            "links in the PR description."
        ),
    )
    parser.add_argument(
        "--version-source",
        choices=["releases", "tags"],
        help=(
            "Whether the pipeline's versions are GitHub releases or only tags. The "
            "PR description links to the release notes only for releases."
        ),
    )
    parser.add_argument(
        "--max-retries",
        type=_non_negative_int,
        default=DEFAULT_N_MAX_RETRIES,
        help=(
            "Maximum number of retries when validation fails. "
            f"Default: {DEFAULT_N_MAX_RETRIES}."
        ),
    )
    parser.add_argument(
        "--diff-file",
        type=Path,
        required=True,
        help=(
            "Path to a file with the diff between the reference version and the "
            "current version."
        ),
    )
    parser.add_argument(
        "--substitutions-reference",
        type=Path,
        default=DEFAULT_SUBSTITUTIONS_REFERENCE,
        help=(
            "Path to the Nipoppy substitutions reference JSON file. "
            f"Default: {DEFAULT_SUBSTITUTIONS_REFERENCE}."
        ),
    )
    parser.add_argument(
        "--log-level",
        default=DEFAULT_LOG_LEVEL,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help=f"Logging level. Default: {DEFAULT_LOG_LEVEL}.",
    )
    return parser


def main() -> None:
    """Curate pipeline config files as set by the command-line arguments."""
    parser = _build_parser()
    args = parser.parse_args()
    logging.basicConfig(
        level=args.log_level,
        format=LOG_FORMAT,
        datefmt=LOG_DATE_FORMAT,
        stream=sys.stderr,
    )
    # Nipoppy's logger logs DEBUG messages regardless of the root level
    logging.getLogger("nipoppy").setLevel(args.log_level)
    if os.getenv("GITHUB_ACTIONS") == "true":
        for handler in logging.getLogger().handlers:
            handler.setFormatter(
                _GitHubActionsFormatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
            )

    update_config_with_llm(
        starting_dir=args.starting_dir,
        output_dir=args.output_dir,
        reference_dir=args.reference_dir,
        max_retries=args.max_retries,
        diff_path=args.diff_file,
        substitutions_reference_path=args.substitutions_reference,
        pr_description_path=args.pr_description_out,
        github_repo=args.github_repo,
        version_source=args.version_source,
    )


if __name__ == "__main__":
    main()
