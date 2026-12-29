from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

import pytest

from pyproject_api import _util
from pyproject_api._util import ensure_empty_dir

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


def test_ensure_empty_dir_on_empty(tmp_path: Path) -> None:
    ensure_empty_dir(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_ensure_empty_dir_on_path_missing(tmp_path: Path) -> None:
    path = tmp_path / "a"
    ensure_empty_dir(path)
    assert list(path.iterdir()) == []


def test_ensure_empty_dir_on_path_file(tmp_path: Path) -> None:
    path = tmp_path / "a"
    path.write_text("")
    ensure_empty_dir(path)
    assert list(path.iterdir()) == []


def test_ensure_empty_dir_on_path_folder(tmp_path: Path) -> None:
    # ├──  a
    # │  ├──  a
    # │  └──  b
    # │     └──  c
    # └──  d
    path = tmp_path / "a"
    path.mkdir()
    (path / "a").write_text("")
    sub_dir = path / "b"
    sub_dir.mkdir()
    (sub_dir / "c").write_text("")
    (tmp_path / "d").write_text("")
    ensure_empty_dir(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("target_name", "target_is_directory"),
    [
        pytest.param("missing", False, id="dangling-file"),
        pytest.param("missing", True, id="dangling-directory"),
        pytest.param("file", False, id="file"),
        pytest.param("folder", True, id="directory"),
    ],
)
def test_ensure_empty_dir_replaces_symlink(tmp_path: Path, target_name: str, target_is_directory: bool) -> None:
    (tmp_path / "file").write_text("keep file")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "c").write_text("keep folder contents")
    path = tmp_path / "a"
    path.symlink_to(tmp_path / target_name, target_is_directory=target_is_directory)
    ensure_empty_dir(path)
    assert not path.is_symlink()
    assert list(path.iterdir()) == []
    assert (tmp_path / "file").read_text() == "keep file"
    assert (folder / "c").read_text() == "keep folder contents"


def test_ensure_empty_dir_on_path_symlink_to_folder(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "c").write_text("")
    path = tmp_path / "a"
    path.mkdir()
    (path / "b").symlink_to(target, target_is_directory=True)
    ensure_empty_dir(path)
    assert list(path.iterdir()) == []
    assert list(target.iterdir()) == [target / "c"]


def test_nested_cleanup_error_propagates(tmp_path: Path, mocker: MockerFixture) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    stale = blocked / "stale.txt"
    stale.write_text("stale metadata")
    failure = PermissionError("file removal refused")
    mocker.patch("os.unlink", autospec=True, side_effect=failure)
    with pytest.raises(PermissionError) as captured:
        ensure_empty_dir(tmp_path)

    assert captured.value is failure
    assert stale.read_text() == "stale metadata"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junctions only")
def test_ensure_empty_dir_replaces_junction(tmp_path: Path) -> None:
    import _winapi  # ruff: ignore[import-outside-top-level] # Windows-only stdlib module

    target = tmp_path / "target"
    target.mkdir()
    victim = target / "keep.txt"
    victim.write_text("keep")
    junction = tmp_path / "junction"
    _winapi.CreateJunction(str(target), str(junction))

    ensure_empty_dir(junction)

    assert not os.path.isjunction(junction)
    assert list(junction.iterdir()) == []
    assert victim.read_text() == "keep"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junctions only")
def test_ensure_empty_dir_replaces_dangling_junction(tmp_path: Path) -> None:
    import _winapi  # ruff: ignore[import-outside-top-level] # Windows-only stdlib module

    target = tmp_path / "gone"
    target.mkdir()
    junction = tmp_path / "dangling"
    _winapi.CreateJunction(str(target), str(junction))
    target.rmdir()

    ensure_empty_dir(junction)

    assert not os.path.isjunction(junction)
    assert list(junction.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows junctions only")
def test_ensure_empty_dir_removes_nested_junction(tmp_path: Path) -> None:
    import _winapi  # ruff: ignore[import-outside-top-level] # Windows-only stdlib module

    target = tmp_path / "target"
    target.mkdir()
    victim = target / "keep.txt"
    victim.write_text("keep")
    parent = tmp_path / "parent"
    parent.mkdir()
    _winapi.CreateJunction(str(target), str(parent / "nested"))

    ensure_empty_dir(parent)

    assert list(parent.iterdir()) == []
    assert victim.read_text() == "keep"


def test_ensure_empty_dir_junction_mocked(tmp_path: Path, mocker: MockerFixture) -> None:
    top = tmp_path / "top"
    parent = tmp_path / "parent"
    parent.mkdir()
    nested = parent / "nested"
    nested.mkdir()

    mocker.patch.object(_util, "_is_junction", autospec=True, side_effect=lambda p: p in {top, nested})
    rmdir = mocker.patch("pathlib.Path.rmdir", autospec=True)
    mkdir = mocker.patch("pathlib.Path.mkdir", autospec=True)

    ensure_empty_dir(top)
    rmdir.assert_called_once_with(top)
    mkdir.assert_called_once_with(top)

    rmdir.reset_mock()
    ensure_empty_dir(parent)
    rmdir.assert_called_once_with(nested)


def test_ensure_empty_dir_non_windows(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch.object(sys, "platform", "linux")
    target = tmp_path / "dir"
    ensure_empty_dir(target)
    assert list(target.iterdir()) == []
