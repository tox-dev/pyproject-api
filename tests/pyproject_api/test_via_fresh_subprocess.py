from __future__ import annotations

import sys
import threading
from itertools import repeat
from pathlib import Path
from subprocess import Popen  # ruff:ignore[suspicious-subprocess-import]  # inspect the spawned backend
from tempfile import NamedTemporaryFile
from textwrap import dedent
from time import sleep
from typing import TYPE_CHECKING, Final

import pytest

from pyproject_api import BackendFailed, SubprocessFrontend

if TYPE_CHECKING:
    import pytest_mock

    from pyproject_api import SdistResult


@pytest.mark.parametrize(
    "error_type",
    [
        pytest.param(KeyboardInterrupt, id="keyboard-interrupt"),
        pytest.param(SystemExit, id="system-exit"),
        pytest.param(RuntimeError, id="runtime-error"),
    ],
)
def test_interrupted_frontend_cleans_up_backend(
    error_type: type[BaseException], tmp_path: Path, mocker: pytest_mock.MockerFixture
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires=[]\nbuild-backend = "build_tester"\nbackend-path=["."]', encoding="utf-8"
    )
    (tmp_path / "build_tester.py").write_text(
        dedent("""\
            import time

            def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
                time.sleep(60)
                return "demo-1.0-py3-none-any.whl"
        """),
        encoding="utf-8",
    )
    process_constructor: Final[pytest_mock.SpyType] = mocker.spy(sys.modules[SubprocessFrontend.__module__], "Popen")
    mocker.patch("pyproject_api._frontend.sleep", autospec=True, side_effect=error_type("build interrupted"))
    threads_before: Final[set[threading.Thread]] = set(threading.enumerate())

    with pytest.raises(error_type):
        SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1]).build_wheel(tmp_path / "dist")

    process: Final[Popen[str]] = process_constructor.spy_return
    assert isinstance(process, Popen)
    try:
        assert process.poll() is not None
        assert all(thread.daemon for thread in set(threading.enumerate()) - threads_before)
    finally:
        # A failed cleanup test must not leave a live child process.
        process.kill()
        process.wait(timeout=10)


def test_failed_communication_finishes_command(tmp_path: Path, mocker: pytest_mock.MockerFixture) -> None:
    response, _ = _failed_communication(tmp_path, mocker)
    assert not response.exists()


def _failed_communication(tmp_path: Path, mocker: pytest_mock.MockerFixture) -> tuple[Path, OSError]:
    process_constructor = mocker.spy(sys.modules[SubprocessFrontend.__module__], "Popen")
    failure = OSError("pipe read failed")
    mocker.patch.object(Popen, "communicate", autospec=True, side_effect=failure)
    # Cap the number of polls so a regression fails instead of hanging the suite.
    mocker.patch("pyproject_api._frontend.sleep", autospec=True, wraps=sleep, side_effect=repeat(mocker.DEFAULT, 5000))
    with NamedTemporaryFile(dir=tmp_path) as marker:
        mocker.patch("pyproject_api._frontend.NamedTemporaryFile", autospec=True, return_value=marker)
        response = Path(marker.name).with_suffix(".json")
        response.write_text("{", encoding="utf-8")

        with pytest.raises(OSError, match="pipe read failed") as caught:
            SubprocessFrontend(tmp_path, (), "sys", None, ()).send_cmd("_optional_hooks")

    assert caught.value is failure
    process: Final[Popen[str]] = process_constructor.spy_return
    assert process.returncode is not None
    for pipe in (process.stdin, process.stdout, process.stderr):
        assert pipe is not None
        assert pipe.closed
    return response, failure


def test_locked_response_preserves_pipe_failure(tmp_path: Path, mocker: pytest_mock.MockerFixture) -> None:
    mocker.patch.object(Path, "unlink", autospec=True, side_effect=PermissionError("file locked"))
    response, failure = _failed_communication(tmp_path, mocker)
    assert response.read_text(encoding="utf-8") == "{"
    assert failure.__notes__ == [f"Could not remove {response}: file locked"]


def test_locked_response_preserves_backend_failure(tmp_path: Path, mocker: pytest_mock.MockerFixture) -> None:
    with NamedTemporaryFile(dir=tmp_path) as marker:
        mocker.patch("pyproject_api._frontend.NamedTemporaryFile", autospec=True, return_value=marker)
        response = Path(marker.name).with_suffix(".json")
        response.write_text('{"code": 1, "exc_type": "ValueError", "exc_msg": "bad input"}', encoding="utf-8")
        mocker.patch.object(Popen, "communicate", autospec=True, return_value=("build log", "diagnostic"))
        mocker.patch.object(Path, "unlink", autospec=True, side_effect=PermissionError("file locked"))

        with pytest.raises(BackendFailed) as caught:
            SubprocessFrontend(tmp_path, (), "sys", None, ()).send_cmd("_optional_hooks")

    failure = caught.value
    assert (failure.code, failure.exc_type, failure.exc_msg) == (1, "ValueError", "bad input")
    assert (failure.out, failure.err) == ("build log", "diagnostic")
    assert failure.__notes__ == [f"Could not remove {response}: file locked"]


@pytest.mark.parametrize(
    ("raw_bytes", "expected_fragment"),
    [
        pytest.param(b"", "is invalid:", id="empty"),
        pytest.param(b'{"return": ', "is invalid:", id="truncated"),
        pytest.param(b"\xff\xfe", "is invalid:", id="undecodable"),
        pytest.param(b"null", "expected a JSON object, got NoneType", id="null"),
        pytest.param(b'["return"]', "expected a JSON object, got list", id="list"),
        pytest.param(b'"return"', "expected a JSON object, got str", id="str"),
    ],
)
def test_invalid_response_file_raises_backend_failed(
    raw_bytes: bytes,
    expected_fragment: str,
    tmp_path: Path,
    mocker: pytest_mock.MockerFixture,
) -> None:
    with NamedTemporaryFile(dir=tmp_path) as marker:
        mocker.patch("pyproject_api._frontend.NamedTemporaryFile", autospec=True, return_value=marker)
        response = Path(marker.name).with_suffix(".json")
        response.write_bytes(raw_bytes)
        mocker.patch.object(Popen, "communicate", autospec=True, return_value=("build stdout", "backend stderr"))

        with pytest.raises(BackendFailed) as caught:
            SubprocessFrontend(tmp_path, (), "sys", None, ()).send_cmd("_optional_hooks")

    failure = caught.value
    assert (failure.code, failure.exc_type) == (1, "RuntimeError")
    assert expected_fragment in failure.exc_msg
    assert str(response) in failure.exc_msg
    assert (failure.out, failure.err) == ("build stdout", "backend stderr")
    assert not response.exists()


def test_backend_path_keeps_existing_pythonpath(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deps: Final[Path] = tmp_path / "deps"
    deps.mkdir()
    (deps / "helper.py").write_text('NAME = "demo-1.0.tar.gz"\n', encoding="utf-8")
    # same name as the in-tree backend, so it would shadow it if PYTHONPATH came before backend-path
    (deps / "build_tester.py").write_text('raise ImportError("PYTHONPATH shadowed backend-path")\n', encoding="utf-8")
    project: Final[Path] = tmp_path / "project"
    (project / "_build").mkdir(parents=True)
    (project / "pyproject.toml").write_text(
        '[build-system]\nrequires=[]\nbuild-backend = "build_tester"\nbackend-path=["_build"]', encoding="utf-8"
    )
    (project / "_build" / "build_tester.py").write_text(
        dedent("""\
            import helper

            def build_sdist(sdist_directory, config_settings=None):
                return helper.NAME
        """),
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(deps))

    frontend: Final[SubprocessFrontend] = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(project)[:-1])
    result: Final[SdistResult] = frontend.build_sdist(tmp_path / "dist")

    assert result.sdist == tmp_path / "dist" / "demo-1.0.tar.gz"


@pytest.mark.parametrize("name", ["_backend", "_util"])
def test_backend_path_module_not_shadowed_by_frontend_files(tmp_path: Path, name: str) -> None:
    # the backend runs as a script, so Python puts the pyproject_api folder first on sys.path
    (tmp_path / "pyproject.toml").write_text(
        f'[build-system]\nrequires=[]\nbuild-backend = "{name}"\nbackend-path=["."]', encoding="utf-8"
    )
    (tmp_path / f"{name}.py").write_text(
        dedent("""\
            def build_sdist(sdist_directory, config_settings=None):
                return "demo-1.0.tar.gz"
        """),
        encoding="utf-8",
    )

    frontend: Final[SubprocessFrontend] = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])
    result: Final[SdistResult] = frontend.build_sdist(tmp_path / "dist")

    assert result.sdist == tmp_path / "dist" / "demo-1.0.tar.gz"
