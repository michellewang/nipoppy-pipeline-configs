#!/usr/bin/env python3
"""Choose the newest Python version that a pipeline's pyproject.toml accepts."""

import argparse
import sys
import tomllib
from pathlib import Path

from packaging.specifiers import SpecifierSet


def choose_python_version(pyproject_path: Path, max_version: str) -> str:
    """Return the newest Python version that ``pyproject_path`` accepts.

    The version is ``major.minor``, at most ``max_version``, and satisfies
    ``requires-python``. Without ``requires-python``, returns ``max_version``.
    Raises FileNotFoundError if ``pyproject_path`` doesn't exist, and ValueError
    if no version fits.
    """
    if not pyproject_path.is_file():
        raise FileNotFoundError(f"{pyproject_path} not found.")
    project = tomllib.loads(pyproject_path.read_text()).get("project", {})
    required = SpecifierSet(project.get("requires-python", ""))
    major, max_minor = map(int, max_version.split("."))
    for minor in range(max_minor, -1, -1):
        version = f"{major}.{minor}"
        if required.contains(version):
            return version
    raise ValueError(
        f"No Python {major}.x up to {max_version} satisfies "
        f"requires-python {required}."
    )


def _build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Print the newest Python version, up to --max-version, that the "
            "pipeline's pyproject.toml accepts."
        )
    )
    parser.add_argument(
        "repo_dir", type=Path, help="Pipeline repo containing pyproject.toml."
    )
    parser.add_argument(
        "--max-version", required=True, help="Newest Python version, e.g. 3.14."
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        help="GitHub Actions output file to append python_version=<version> to.",
    )
    return parser


def main() -> None:
    """Choose the Python version for the pipeline given on the command line."""
    args = _build_parser().parse_args()
    try:
        version = choose_python_version(
            args.repo_dir / "pyproject.toml", args.max_version
        )
    except (FileNotFoundError, ValueError) as error:
        sys.exit(f"::error::Can't choose a Python version: {error}")
    print(version)
    if args.github_output is not None:
        with args.github_output.open("a") as file:
            file.write(f"python_version={version}\n")


if __name__ == "__main__":
    main()
