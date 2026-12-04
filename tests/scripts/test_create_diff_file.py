"""Test the diff file creation script."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

DPATH_ROOT = Path(__file__).resolve().parents[2]


def _load_create_diff_file_module():
    fpath_script = DPATH_ROOT / "scripts" / "create_diff_file.py"
    spec = importlib.util.spec_from_file_location("create_diff_file", fpath_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_create_diff_file_module()

CHANGED_PATHS = [
    "fmriprep/cli/parser.py",
    "fmriprep/tests/test_parser.py",
    "fmriprep/subdir/tests/fixture.py",
    "fmriprep/tests.py",
    "fmriprep/conftest.py",
    "fmriprep/subdir/conftest.py",
    "fmriprep/utils/test_helpers.py",
    "fmriprep/utils/test_helpers.txt",
    "fmriprep/cli/__init__.py",
    "README.md",
]


def _run_git_mock(outputs):
    calls = []

    def _run(command, *args, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=outputs.pop(0), stderr="")

    return _run, calls


def test_filter_paths_keeps_source_files():
    kept = MODULE._filter_paths(CHANGED_PATHS, "fmriprep")
    assert kept == [
        "fmriprep/cli/parser.py",
        "fmriprep/tests.py",
        "fmriprep/utils/test_helpers.txt",
        "fmriprep/cli/__init__.py",
    ]


def test_filter_paths_excludes_tests_directory_anywhere():
    kept = MODULE._filter_paths(
        [
            "fmriprep/tests/test_parser.py",
            "fmriprep/subdir/tests/fixture.py",
            "fmriprep/tests.py",
        ],
        "fmriprep",
    )
    assert kept == ["fmriprep/tests.py"]


def test_filter_paths_excludes_conftest_and_test_files():
    kept = MODULE._filter_paths(
        [
            "fmriprep/conftest.py",
            "fmriprep/subdir/conftest.py",
            "fmriprep/utils/test_helpers.py",
            "fmriprep/utils/test_helpers.txt",
        ],
        "fmriprep",
    )
    assert kept == ["fmriprep/utils/test_helpers.txt"]


def test_filter_paths_drops_files_outside_source_directory():
    kept = MODULE._filter_paths(
        ["README.md", "fmriprep/cli/parser.py", "docs/guide.md"], "fmriprep"
    )
    assert kept == ["fmriprep/cli/parser.py"]


def test_create_diff_file_writes_filtered_diff(mocker, tmp_path):
    output_path = tmp_path / "diff.txt"
    git_mock, calls = _run_git_mock(
        [
            "\n".join(CHANGED_PATHS),
            "--- a/fmriprep/cli/parser.py\n+++ b/fmriprep/cli/parser.py\n",
        ]
    )
    mocker.patch.object(MODULE.subprocess, "run", side_effect=git_mock)

    diff = MODULE.create_diff_file(
        "pipeline-repo", "24.1.1", "25.2.4", "fmriprep", output_path
    )

    assert diff == "--- a/fmriprep/cli/parser.py\n+++ b/fmriprep/cli/parser.py\n"
    assert output_path.read_text() == diff
    assert calls[0][:4] == ["git", "-C", "pipeline-repo", "diff"]
    filtered_cmd = calls[1]
    assert "fmriprep/cli/parser.py" in filtered_cmd
    assert "fmriprep/conftest.py" not in filtered_cmd
    assert "fmriprep/tests/test_parser.py" not in filtered_cmd


def test_create_diff_file_writes_empty_when_no_kept_files(mocker, tmp_path):
    output_path = tmp_path / "diff.txt"
    git_mock, calls = _run_git_mock(["\n".join(["README.md", "fmriprep/conftest.py"])])
    mocker.patch.object(MODULE.subprocess, "run", side_effect=git_mock)

    MODULE.create_diff_file(
        "pipeline-repo", "24.1.1", "25.2.4", "fmriprep", output_path
    )

    assert output_path.read_text() == ""
    assert len(calls) == 1


def test_create_diff_file_accepts_empty_source_code_directory(mocker, tmp_path):
    output_path = tmp_path / "diff.txt"
    git_mock, calls = _run_git_mock(["\n".join(CHANGED_PATHS)])
    mocker.patch.object(MODULE.subprocess, "run", side_effect=git_mock)

    diff = MODULE.create_diff_file("pipeline-repo", "24.1.1", "25.2.4", "", output_path)

    assert diff == ""
    assert output_path.read_text() == ""
    assert len(calls) == 1


def test_create_diff_file_accepts_empty_versions(mocker, tmp_path):
    output_path = tmp_path / "diff.txt"
    git_mock, calls = _run_git_mock(
        [
            "\n".join(["fmriprep/cli/parser.py"]),
            "patch line",
        ]
    )
    mocker.patch.object(MODULE.subprocess, "run", side_effect=git_mock)

    MODULE.create_diff_file("pipeline-repo", "", "", "fmriprep", output_path)

    assert output_path.read_text() == "patch line"
    assert calls[0][:6] == ["git", "-C", "pipeline-repo", "diff", "--name-only", ""]


def test_create_diff_file_raises_on_git_failure(mocker, tmp_path):
    mocker.patch.object(
        MODULE.subprocess,
        "run",
        return_value=SimpleNamespace(returncode=128, stdout="", stderr="fatal: bad"),
    )
    with pytest.raises(RuntimeError, match="git diff --name-only"):
        MODULE.create_diff_file(
            "pipeline-repo", "24.1.1", "25.2.4", "fmriprep", tmp_path / "diff.txt"
        )


def test_build_parser_uses_flags():
    parser = MODULE._build_parser()
    for flag in [
        "--repo-path",
        "--reference-version",
        "--version",
        "--source-code-directory",
        "--output-path",
    ]:
        assert any(flag in action.option_strings for action in parser._actions)


def test_main_writes_output(mocker, tmp_path):
    output_path = tmp_path / "diff.txt"
    git_mock, _ = _run_git_mock(
        [
            "fmriprep/cli/parser.py",
            "patch line",
        ]
    )
    mocker.patch.object(MODULE.subprocess, "run", side_effect=git_mock)
    mocker.patch(
        "argparse.ArgumentParser.parse_args",
        return_value=SimpleNamespace(
            repo_path="pipeline-repo",
            reference_version="24.1.1",
            version="25.2.4",
            source_code_directory="fmriprep",
            output_path=str(output_path),
        ),
    )

    MODULE.main()

    assert output_path.read_text() == "patch line"
