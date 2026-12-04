"""Test the script that chooses the Python version to install a pipeline with."""

import importlib.util
import sys
from pathlib import Path

import pytest

DPATH_ROOT = Path(__file__).resolve().parents[2]


def _load_module():
    fpath_script = DPATH_ROOT / "scripts" / "choose_python_version.py"
    spec = importlib.util.spec_from_file_location("choose_python_version", fpath_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


choose_python_version = _load_module()


def _write_pyproject(dpath: Path, requires_python: str | None) -> Path:
    fpath = dpath / "pyproject.toml"
    lines = ["[project]", 'name = "pipeline"']
    if requires_python is not None:
        lines.append(f'requires-python = "{requires_python}"')
    fpath.write_text("\n".join(lines) + "\n")
    return fpath


@pytest.mark.parametrize(
    "requires_python,expected",
    [
        (">=3.10", "3.14"),
        (">=3.9,<3.12", "3.11"),
        ("<3.13,!=3.12.*", "3.11"),
        (None, "3.14"),
    ],
)
def test_choose_python_version(tmp_path, requires_python, expected):
    fpath = _write_pyproject(tmp_path, requires_python)
    assert choose_python_version.choose_python_version(fpath, "3.14") == expected


def test_choose_python_version_none_fits(tmp_path):
    fpath = _write_pyproject(tmp_path, ">=3.13")
    with pytest.raises(ValueError, match="up to 3.12"):
        choose_python_version.choose_python_version(fpath, "3.12")


def test_choose_python_version_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        choose_python_version.choose_python_version(tmp_path / "pyproject.toml", "3.14")


def test_main_writes_github_output(tmp_path, monkeypatch, capsys):
    _write_pyproject(tmp_path, ">=3.10,<3.13")
    fpath_output = tmp_path / "github-output"
    fpath_output.write_text("existing=1\n")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "choose_python_version.py",
            str(tmp_path),
            "--max-version",
            "3.14",
            "--github-output",
            str(fpath_output),
        ],
    )
    choose_python_version.main()
    assert capsys.readouterr().out == "3.12\n"
    assert fpath_output.read_text() == "existing=1\npython_version=3.12\n"


def test_main_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        ["choose_python_version.py", str(tmp_path), "--max-version", "3.14"],
    )
    with pytest.raises(SystemExit, match="::error::Can't choose a Python version"):
        choose_python_version.main()
