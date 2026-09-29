#!/usr/bin/env python3
"""Update a template pipeline config files using a provider-agnostic LLM."""

import argparse
import json
import logging
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from nipoppy.config.pipeline import BasePipelineConfig

logger = logging.getLogger(__name__)

ENV_LLM_API_KEY = "LLM_API_KEY"
ENV_LLM_MODEL = "LLM_MODEL"
ENV_LLM_BASE_URL = "LLM_BASE_URL"

DEFAULT_N_MAX_RETRIES = 3

# pipeline config file
CONFIG_FILENAME = "config.json"

# step file names that are referenced in a pipeline config
STEP_FILE_KEYS = [
    "INVOCATION_FILE",
    "DESCRIPTOR_FILE",
    "HPC_CONFIG_FILE",
    "TRACKER_CONFIG_FILE",
    "PYBIDS_IGNORE_FILE",
]


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for the LLM."""

    def __init__(self, api_key: str, model: str, base_url: str):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url


@dataclass(frozen=True)
class FileEntry:
    """A config file referenced by a pipeline step."""

    role: str
    path: Path
    step_name: str | None = None


@dataclass(frozen=True)
class Context:
    """Context related to a pipeline."""

    pipeline_name: str
    pipeline_version: str
    pipeline_type: str
    config_dir: Path
    variables: dict[str, str]
    generated_files: dict[str, FileEntry]
    reference_dir: Path | None
    reference_files: dict[str, FileEntry]
    changelog: str | None


def _get_llm_config_from_env():
    """Get the LLM configuration from environment variables."""
    api_key = os.getenv(ENV_LLM_API_KEY)
    model = os.getenv(ENV_LLM_MODEL)
    base_url = os.getenv(ENV_LLM_BASE_URL)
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


def _call_llm(llm_config: LLMConfig, system_prompt, user_prompt, temperature=0):
    """Call an OpenAI-compatible chat completions API and return the text."""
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
    try:
        with urllib.request.urlopen(request) as response:
            response_body = json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        response_body = error.read().decode()
        raise RuntimeError(
            f"LLM request failed with HTTP {error.code}: {response_body}"
        ) from error
    try:
        return response_body["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as error:
        raise RuntimeError(f"Unexpected LLM response: {response_body}") from error


def _read_config(config_dir):
    """Read and validate the pipeline config.json in a config directory."""
    config_path = Path(config_dir) / CONFIG_FILENAME
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found at {config_path}.")
    return BasePipelineConfig(**json.loads(config_path.read_text()))


def _file_key(step_name, role):
    """Build a unique key for a step config file."""
    return f"{step_name}:{role}"


def _enumerate_step_files(config, config_dir):
    """Enumerate step config files that exist in a config directory."""
    files = {}
    for step in config.STEPS:
        step_name = step.NAME
        for role in STEP_FILE_KEYS:
            template = getattr(step, role, None)
            if template is None:
                continue
            file_path = Path(config_dir) / str(template)
            files[_file_key(step_name, role)] = FileEntry(
                role=role, path=file_path, step_name=step_name
            )
    return files


def _resolve_reference(config, config_dir, reference_version):
    """Resolve the previous curated config directory, if available."""
    if reference_version is None:
        return None, {}
    reference_dir = Path(config_dir).parent / f"{config.NAME}-{reference_version}"

    reference_config = _read_config(reference_dir)
    return reference_dir, _enumerate_step_files(reference_config, reference_dir)


def _read_changelog(changelog_path):
    """Read the changelog text from a file, if provided."""
    if changelog_path is None:
        return None
    changelog_path = Path(changelog_path)
    if not changelog_path.is_file():
        return None
    return changelog_path.read_text()


def _build_context(config_dir, reference_version=None, changelog_path=None):
    """Build the prompt context from reference configs and pipeline metadata."""
    config_dir = Path(config_dir)
    config = _read_config(config_dir)
    reference_dir, reference_files = _resolve_reference(
        config, config_dir, reference_version
    )
    return Context(
        pipeline_name=config.NAME,
        pipeline_version=config.VERSION,
        pipeline_type=config.PIPELINE_TYPE.value,
        config_dir=config_dir,
        variables=config.VARIABLES,
        generated_files=_enumerate_step_files(config, config_dir),
        reference_dir=reference_dir,
        reference_files=reference_files,
        changelog=_read_changelog(changelog_path),
    )


def _curate_config_files(config_dir, llm_config, context, max_retries):
    """Curate the config files using the LLM, retrying on validation failures."""
    raise NotImplementedError("Config curation will be implemented in a later step.")


def _validate_output(config_dir):
    """Validate the curated config directory and return a list of issues."""
    raise NotImplementedError("Validation will be implemented in a later step.")


def update_config_with_llm(
    config_dir: str | Path,
    reference_version: str | None = None,
    max_retries: int = DEFAULT_N_MAX_RETRIES,
    changelog_path: str | Path | None = None,
):
    """Update pipeline config files using an LLM."""
    llm_config = _get_llm_config_from_env()

    config_dir = Path(config_dir)
    if not (config_dir / "config.json").is_file():
        raise FileNotFoundError(f"config.json not found in {config_dir}.")
    logger.info(f"Found config directory: {config_dir}")

    context = _build_context(config_dir, reference_version, changelog_path)
    _curate_config_files(config_dir, llm_config, context, max_retries)
    issues = _validate_output(config_dir)
    if issues:
        raise RuntimeError(f"Config still has issues after curation: {issues}")


def _build_parser():
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Update template pipeline config files using an LLM. Configure the "
            f"provider via the {ENV_LLM_API_KEY}, {ENV_LLM_MODEL}, "
            f"and {ENV_LLM_BASE_URL} environment variables."
        )
    )
    parser.add_argument(
        "config_dir",
        type=Path,
        help="Path to the pipeline config directory to update.",
    )
    parser.add_argument(
        "--reference-version",
        help="Version of the previous curated config directory to use as a reference.",
    )
    parser.add_argument(
        "--pr-description-out",
        type=Path,
        help="Path to write a markdown PR description summarizing the changes.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_N_MAX_RETRIES,
        help="Maximum number of retries when validation fails.",
    )
    parser.add_argument(
        "--changelog",
        type=Path,
        help="Path to a file with release notes for the new pipeline version.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level.",
    )
    return parser


def main():
    """Run the update pipeline for a config directory."""
    parser = _build_parser()
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, stream=sys.stderr)

    update_config_with_llm(
        config_dir=args.config_dir,
        reference_version=args.reference_version,
        max_retries=args.max_retries,
        changelog_path=args.changelog,
    )


if __name__ == "__main__":
    main()
