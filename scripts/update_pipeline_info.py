#!/usr/bin/env python3
"""Add a pipeline version to the existing versions in the pipeline info file."""

import argparse
from pathlib import Path

import yaml

# keys in pipeline info file
PIPELINES_KEY = "pipelines"
NAME_KEY = "name"
EXISTING_VERSIONS_KEY = "existing-versions"


class _IndentedListDumper(yaml.SafeDumper):
    """YAML dumper that indents list items under their key."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def update_pipeline_info(config_path: Path, name: str, version: str) -> None:
    """Append ``version`` to the existing versions of pipeline ``name``.

    Does nothing if the version is already listed. Raises ValueError if the
    pipeline is not in ``config_path``. Comments in the file are not kept.
    """
    config = yaml.safe_load(config_path.read_text())
    pipelines = [
        pipeline
        for pipeline in config.get(PIPELINES_KEY, [])
        if pipeline.get(NAME_KEY) == name
    ]
    if not pipelines:
        raise ValueError(f"Pipeline {name!r} not found in {config_path}.")
    for pipeline in pipelines:
        existing_versions = pipeline.setdefault(EXISTING_VERSIONS_KEY, [])
        if version not in existing_versions:
            existing_versions.append(version)
    config_path.write_text(
        yaml.dump(config, Dumper=_IndentedListDumper, sort_keys=False)
    )


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Add a pipeline version to the existing versions in the pipeline info "
            "file."
        )
    )
    parser.add_argument(
        "config_path", type=Path, help="Path to the pipeline info YAML file."
    )
    parser.add_argument("--name", required=True, help="Pipeline name.")
    parser.add_argument("--version", required=True, help="Pipeline version to add.")
    return parser


def main() -> None:
    """Add the version given on the command line."""
    args = _build_parser().parse_args()
    update_pipeline_info(args.config_path, args.name, args.version)


if __name__ == "__main__":
    main()
