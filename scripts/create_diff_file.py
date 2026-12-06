#!/usr/bin/env python3
"""Create a diff between two versions of a repository, excluding test files."""

import argparse
import subprocess
from pathlib import Path


def _run_git(repo_path: Path, arguments):
    """Run a git command and return its stdout, raising on failure."""
    result = subprocess.run(
        ["git", "-C", str(repo_path), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(arguments)} failed with exit code "
            f"{result.returncode}: {result.stderr.strip()}"
        )
    return result.stdout


def _get_changed_files(repo_path: Path, reference_version, version):
    """Get the paths of files changed between two versions."""
    return _run_git(
        repo_path, ["diff", "--name-only", reference_version, version]
    ).splitlines()


def _filter_paths(changed_paths, source_code_directory: str):
    """Keep only source paths, excluding test-related files."""
    prefix = source_code_directory.rstrip("/") + "/"
    kept_paths = []
    for raw_path in changed_paths:
        if not raw_path.startswith(prefix):
            continue
        parts = raw_path.split("/")
        if "tests" in parts:
            continue
        basename = parts[-1]
        if basename == "conftest.py":
            continue
        if basename.startswith("test_") and basename.endswith(".py"):
            continue
        kept_paths.append(raw_path)
    return kept_paths


def _get_diff_for_files(repo_path: Path, reference_version, version, file_paths):
    """Get the unified diff for a set of file paths between two versions."""
    return _run_git(repo_path, ["diff", reference_version, version, "--", *file_paths])


def create_diff_file(
    repo_path: str | Path,
    reference_version,
    version,
    source_code_directory: str,
    output_path: str | Path,
):
    """Write the diff between two pipeline versions, excluding test files."""
    repo_path = Path(repo_path)
    output_path = Path(output_path)

    changed_paths = _get_changed_files(repo_path, reference_version, version)
    kept_paths = _filter_paths(changed_paths, source_code_directory)
    if kept_paths:
        diff = _get_diff_for_files(repo_path, reference_version, version, kept_paths)
    else:
        diff = ""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(diff)
    return diff


def _build_parser():
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="Create a diff between two versions of a pipeline, "
        "excluding test files."
    )
    parser.add_argument(
        "--repo-path",
        type=Path,
        required=True,
        help="Path to the pipeline repository checkout.",
    )
    parser.add_argument(
        "--reference-version",
        required=True,
        help="Version (git tag) to diff from.",
    )
    parser.add_argument(
        "--version",
        required=True,
        help="Version (git tag) to diff to.",
    )
    parser.add_argument(
        "--source-code-directory",
        type=str,
        required=True,
        help="Directory inside the repo containing the source code.",
    )
    parser.add_argument(
        "--output-path",
        type=Path,
        required=True,
        help="Path to write the diff to.",
    )
    return parser


def main():
    """Run the diff creation for a pipeline."""
    parser = _build_parser()
    args = parser.parse_args()
    create_diff_file(
        args.repo_path,
        args.reference_version,
        args.version,
        args.source_code_directory,
        args.output_path,
    )


if __name__ == "__main__":
    main()
