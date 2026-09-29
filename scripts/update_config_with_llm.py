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

logger = logging.getLogger(__name__)

ENV_LLM_API_KEY = "LLM_API_KEY"
ENV_LLM_MODEL = "LLM_MODEL"
ENV_LLM_BASE_URL = "LLM_BASE_URL"

DEFAULT_N_MAX_RETRIES = 3


@dataclass
class LLMConfig:
    """Configuration for the LLM."""

    def __init__(self, api_key: str, model: str, base_url: str):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url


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


def _build_context(config_dir, pipeline_info_path):
    """Build the prompt context from reference configs and pipeline metadata."""
    raise NotImplementedError("Context building will be implemented in a later step.")


def _curate_config_files(config_dir, llm_config, context, max_retries):
    """Curate the config files using the LLM, retrying on validation failures."""
    raise NotImplementedError("Config curation will be implemented in a later step.")


def _validate_output(config_dir):
    """Validate the curated config directory and return a list of issues."""
    raise NotImplementedError("Validation will be implemented in a later step.")


def update_config_with_llm(
    config_dir: str | Path,
    pipeline_info_path: str | Path,
    max_retries: int = DEFAULT_N_MAX_RETRIES,
):
    """Update pipeline config files using an LLM."""
    llm_config = _get_llm_config_from_env()

    config_dir = Path(config_dir)
    if not (config_dir / "config.json").is_file():
        raise FileNotFoundError(f"config.json not found in {config_dir}.")
    logger.info(f"Found config directory: {config_dir}")

    context = _build_context(config_dir, pipeline_info_path)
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
        required=True,
        help="Path to the pipeline config directory to update.",
    )
    parser.add_argument(
        "--pipeline-info",
        type=Path,
        help="Path to the pipeline info YAML file used to locate the previous version.",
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
        pipeline_info_path=args.pipeline_info,
        max_retries=args.max_retries,
    )


if __name__ == "__main__":
    main()
