from __future__ import annotations

import json
import os
import pickle  # ruff:ignore[suspicious-pickle-import]  # tests that the exception survives pickling
import re
import subprocess  # ruff:ignore[suspicious-subprocess-import]  # runs the frontend in a child process
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, Final, Literal

import pytest
from packaging.requirements import Requirement

from pyproject_api import BackendFailed, SubprocessFrontend

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest_mock


@pytest.fixture
def local_builder(tmp_path: Path) -> Callable[[str], Path]:
    def _f(content: str) -> Path:
        toml = '[build-system]\nrequires=[]\nbuild-backend = "build_tester"\nbackend-path=["."]'
        (tmp_path / "pyproject.toml").write_text(toml)
        (tmp_path / "build_tester.py").write_text(dedent(content))
        return tmp_path

    return _f


def test_missing_backend(local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder("")
    (tmp_path / "pyproject.toml").write_text('[build-system]\nrequires=[]\nbuild-backend = "build_tester"')
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])
    with pytest.raises(BackendFailed) as context:
        frontend.build_wheel(tmp_path / "wheel")
    exc = context.value
    assert (exc.exc_type, exc.code) == ("RuntimeError", 1)
    assert "failed to start backend" in exc.err
    assert "ModuleNotFoundError: No module named " in exc.err


def test_relative_project_folder(local_builder: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    root = local_builder("""
        def get_requires_for_build_wheel(config_settings=None):
            return ["wheel"]
        """)
    monkeypatch.chdir(root.parent)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(Path(root.name))[:-1])

    assert frontend.get_requires_for_build_wheel().requires == (Requirement("wheel"),)


def test_backend_path_with_path_separator(local_builder: Callable[[str], Path]) -> None:
    root = local_builder("""
        def get_requires_for_build_wheel(config_settings=None):
            return ["wheel"]
        """)
    backend = root / f"backend{os.pathsep}folder"
    backend.mkdir()
    (root / "build_tester.py").rename(backend / "build_tester.py")
    (root / "pyproject.toml").write_text(
        f'[build-system]\nrequires=[]\nbuild-backend="build_tester"\nbackend-path=["{backend.name}"]'
    )
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])

    assert frontend.get_requires_for_build_wheel().requires == (Requirement("wheel"),)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows drops trailing spaces from names")
def test_backend_path_with_trailing_space(tmp_path: Path) -> None:  # pragma: win32 no cover
    backend: Final[Path] = tmp_path / "backend "
    backend.mkdir()
    (backend / "build_tester.py").write_text(
        "def get_requires_for_build_wheel(config_settings=None):\n    return ['wheel']\n"
    )
    frontend: Final[SubprocessFrontend] = SubprocessFrontend(tmp_path, (backend,), "build_tester", None, ())

    assert frontend.get_requires_for_build_wheel().requires == (Requirement("wheel"),)


@pytest.mark.parametrize(
    "hook",
    [
        pytest.param("prepare_metadata_for_build_wheel", id="wheel"),
        pytest.param("prepare_metadata_for_build_editable", id="editable"),
    ],
)
def test_relative_project_folder_rejects_root_as_metadata_directory(
    hook: str, local_builder: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = local_builder("")
    monkeypatch.chdir(root.parent)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(Path(root.name))[:-1])

    with pytest.raises(RuntimeError, match="the project root and the metadata directory can't be the same"):
        getattr(frontend, hook)(Path(root.name))

    assert {path.name for path in root.iterdir()} == {"pyproject.toml", "build_tester.py"}


@pytest.fixture
def isolated_build_wheel() -> Callable[[Path, str, int], tuple[str, str]]:
    script = dedent("""
        import sys
        from pathlib import Path
        from pyproject_api import SubprocessFrontend

        root = Path(sys.argv[1])
        frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])
        result = frontend.build_wheel(root / "dist", config_settings={"payload": "y" * int(sys.argv[3])})
        print(result.wheel.name)
        print(getattr(result, sys.argv[2]), end="")
        """)

    def _f(root: Path, output: str, payload_size: int) -> tuple[str, str]:
        # Run the frontend in a child process so a hang fails on the timeout instead of stalling pytest.
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", script, str(root), output, str(payload_size)],
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=True,
        )
        assert not result.stderr
        wheel, captured = result.stdout.split("\n", 1)
        return wheel, captured

    return _f


@pytest.mark.parametrize(
    ("stream", "output"), [pytest.param("stdout", "out", id="stdout"), pytest.param("stderr", "err", id="stderr")]
)
def test_large_command_with_backend_output(
    stream: str,
    output: str,
    local_builder: Callable[[str], Path],
    isolated_build_wheel: Callable[[Path, str, int], tuple[str, str]],
) -> None:
    tmp_path = local_builder(f"""
        import sys

        sys.{stream}.write("x" * 1048576)
        sys.{stream}.flush()

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            assert config_settings == {{"payload": "y" * 1048576}}
            return "demo-1.0-py3-none-any.whl"
        """)
    wheel, captured = isolated_build_wheel(tmp_path, output, 1048576)
    assert (wheel, "x" * 1048576 in captured) == ("demo-1.0-py3-none-any.whl", True)


@pytest.mark.parametrize(
    ("stream", "output"), [pytest.param("stdout", "out", id="stdout"), pytest.param("stderr", "err", id="stderr")]
)
def test_backend_output_with_invalid_bytes(
    stream: str,
    output: str,
    local_builder: Callable[[str], Path],
    isolated_build_wheel: Callable[[Path, str, int], tuple[str, str]],
) -> None:
    tmp_path = local_builder(f"""
        import sys

        sys.{stream}.buffer.write(b"before\\xffafter")
        sys.{stream}.flush()

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            return "demo-1.0-py3-none-any.whl"
        """)
    wheel, captured = isolated_build_wheel(tmp_path, output, 0)
    assert (wheel, "before\\xffafter" in captured) == ("demo-1.0-py3-none-any.whl", True)


def test_large_command_with_failed_backend(local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder('raise RuntimeError("backend import failed")')
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        frontend.build_wheel(tmp_path / "dist", config_settings={"payload": "x" * 1048576})

    assert "failed to start backend" in context.value.err
    assert "RuntimeError: backend import failed" in context.value.err


@pytest.mark.parametrize("cmd", [pytest.param("build_wheel", id="wheel"), pytest.param("build_sdist", id="sdist")])
def test_missing_required_cmd(cmd: str, local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder("")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        getattr(frontend, cmd)(tmp_path)
    exc = context.value
    assert f"has no attribute '{cmd}'" in exc.exc_msg
    assert exc.exc_type == "MissingCommand"


def test_empty_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[build-system]")
    root, backend_paths, backend_module, backend_obj, requires, _ = SubprocessFrontend.create_args_from_folder(tmp_path)
    assert root == tmp_path
    assert backend_paths == ()
    assert backend_module == "setuptools.build_meta"
    assert backend_obj == "__legacy__"
    for left, right in zip(requires, (Requirement("setuptools>=40.8.0"), Requirement("wheel")), strict=False):
        assert isinstance(left, Requirement)
        assert str(left) == str(right)


@pytest.mark.parametrize(
    "backend_path",
    [
        pytest.param("../outside", id="parent"),
        pytest.param("{tmp}/outside", id="absolute-outside"),
        pytest.param("{tmp}/project", id="absolute-inside"),
        pytest.param("link", id="symlink-outside"),
        pytest.param("\\u0000", id="nul"),
    ],
)
def test_create_args_from_folder_rejects_out_of_tree_backend_path(tmp_path: Path, backend_path: str) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "link").symlink_to(tmp_path, target_is_directory=True)
    (project / "pyproject.toml").write_text(
        f'[build-system]\nbackend-path = ["{backend_path.format(tmp=tmp_path.as_posix())}"]\nbuild-backend = "b"\n'
    )

    with pytest.raises(ValueError, match=r"backend-path entry .* must be a relative path inside the project"):
        SubprocessFrontend.create_args_from_folder(project)


def test_create_args_from_folder_rejects_unresolvable_backend_path(
    tmp_path: Path, mocker: pytest_mock.MockerFixture
) -> None:
    (tmp_path / "pyproject.toml").write_text('[build-system]\nbackend-path = ["."]\nbuild-backend = "b"\n')
    mocker.patch.object(Path, "resolve", autospec=True, side_effect=RuntimeError("Symlink loop"))

    with pytest.raises(ValueError, match=r"backend-path entry '\.' must be a relative path inside the project"):
        SubprocessFrontend.create_args_from_folder(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows drive-relative and rooted paths")
@pytest.mark.parametrize(
    "backend_path",
    [
        pytest.param("/{posix}", id="rooted-slash"),
        pytest.param(r"\{relative}", id="rooted-backslash"),
        pytest.param("{drive}sub", id="drive-relative"),
    ],
)
def test_create_args_from_folder_rejects_anchored_backend_path(
    tmp_path: Path, backend_path: str
) -> None:  # pragma: win32 cover
    relative = tmp_path.relative_to(tmp_path.anchor)
    entry = backend_path.format(posix=relative.as_posix(), relative=relative, drive=tmp_path.drive)
    (tmp_path / "pyproject.toml").write_text(f"[build-system]\nbackend-path=[{json.dumps(entry)}]\nbuild-backend='b'\n")

    with pytest.raises(ValueError, match=r"backend-path entry .* must be a relative path inside the project"):
        SubprocessFrontend.create_args_from_folder(tmp_path)


@pytest.fixture(scope="session")
def demo_pkg_inline() -> Path:
    return Path(__file__).absolute().parent / "demo_pkg_inline"


@pytest.mark.parametrize(
    ("target", "attribute"),
    [
        pytest.param("sdist", "sdist", id="sdist"),
        pytest.param("wheel", "wheel", id="wheel"),
        pytest.param("editable", "wheel", id="editable"),
    ],
)
@pytest.mark.parametrize(
    "directory_for",
    [
        pytest.param(lambda _: Path("artifacts"), id="relative"),
        pytest.param(lambda tmp_path: tmp_path / "artifacts", id="absolute"),
    ],
)
def test_build_output_from_caller_directory(
    target: str,
    attribute: str,
    directory_for: Callable[[Path], Path],
    tmp_path: Path,
    demo_pkg_inline: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    directory = directory_for(tmp_path)

    artifact = getattr(getattr(frontend, f"build_{target}")(directory), attribute)

    assert artifact.parent == directory
    assert artifact.is_file()
    assert artifact.absolute().parent == tmp_path / "artifacts"


@pytest.mark.parametrize("target", [pytest.param("wheel", id="wheel"), pytest.param("editable", id="editable")])
@pytest.mark.parametrize(
    "directory_for",
    [
        pytest.param(lambda _: Path("metadata"), id="relative"),
        pytest.param(lambda caller: caller / "metadata", id="absolute"),
    ],
)
def test_prepare_metadata_from_caller_directory(
    target: str,
    directory_for: Callable[[Path], Path],
    tmp_path: Path,
    local_builder: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = local_builder(r"""
        from pathlib import Path

        def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
            metadata = Path(metadata_directory) / "demo.dist-info"
            metadata.mkdir()
            (metadata / "METADATA").write_text("Name: demo\nVersion: 1.0\n")
            return metadata.name

        prepare_metadata_for_build_editable = prepare_metadata_for_build_wheel
        """)
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])
    directory = directory_for(caller)

    result = getattr(frontend, f"prepare_metadata_for_build_{target}")(directory)

    assert result is not None
    assert result.metadata == directory / "demo.dist-info"
    assert (result.metadata / "METADATA").read_text() == "Name: demo\nVersion: 1.0\n"


@pytest.mark.parametrize("target", [pytest.param("wheel", id="wheel"), pytest.param("editable", id="editable")])
def test_build_with_relative_metadata_directory(
    target: str,
    tmp_path: Path,
    local_builder: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = local_builder("""
        from pathlib import Path

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            assert config_settings == {"source": "relative/source"}
            content = (Path(metadata_directory) / "METADATA").read_text()
            (Path(wheel_directory) / "demo.whl").write_text(content)
            return "demo.whl"

        build_editable = build_wheel
        """)
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)
    metadata = Path("metadata")
    metadata.mkdir()
    (metadata / "METADATA").write_text("existing metadata")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])

    result = getattr(frontend, f"build_{target}")(
        Path("artifacts"), metadata_directory=metadata, config_settings={"source": "relative/source"}
    )

    assert result.wheel == Path("artifacts/demo.whl")
    assert result.wheel.read_text() == "existing metadata"


def test_generic_command_retains_relative_path(local_builder: Callable[[str], Path]) -> None:
    root = local_builder("""
        def echo(path, config_settings):
            return [path, config_settings]
        """)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])

    result, _, _ = frontend.send_cmd("echo", path=Path("relative/path"), config_settings={"source": "relative/source"})

    assert result == [str(Path("relative/path")), {"source": "relative/source"}]


def test_backend_no_prepare_wheel(tmp_path: Path, demo_pkg_inline: Path) -> None:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.prepare_metadata_for_build_wheel(tmp_path)
    assert result is None


def test_backend_build_sdist_demo_pkg_inline(tmp_path: Path, demo_pkg_inline: Path) -> None:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.build_sdist(sdist_directory=tmp_path)
    assert result.sdist == tmp_path / "demo_pkg_inline-1.0.0.tar.gz"


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        pytest.param(
            '[build-system]\nrequires = "setuptools"',
            "build-system.requires must be a list of strings, got 'setuptools'",
            id="requires-string",
        ),
        pytest.param(
            '[build-system]\nrequires = [{name = "setuptools"}]',
            "build-system.requires must be a list of strings, got [{'name': 'setuptools'}]",
            id="requires-table-entry",
        ),
        pytest.param(
            '[build-system]\nbackend-path = "build"',
            "build-system.backend-path must be a list of strings, got 'build'",
            id="backend-path-string",
        ),
        pytest.param(
            "[build-system]\nbuild-backend = 42",
            "build-system.build-backend must be a string, got 42",
            id="build-backend-int",
        ),
        pytest.param('build-system = "setuptools"', "build-system must be a table, got 'setuptools'", id="not-a-table"),
    ],
)
def test_create_args_from_folder_rejects_bad_build_system_type(tmp_path: Path, toml: str, message: str) -> None:
    (tmp_path / "pyproject.toml").write_text(toml)
    with pytest.raises(ValueError, match=rf"^{re.escape(message)}$"):
        SubprocessFrontend.create_args_from_folder(tmp_path)


@pytest.mark.parametrize(
    "backend",
    [
        pytest.param("", id="empty"),
        pytest.param(":build", id="missing-module"),
        pytest.param("example::extra", id="empty-object"),
        pytest.param("example:build:extra", id="second-object"),
        pytest.param(".example", id="leading-dot-module"),
        pytest.param("example.", id="trailing-dot-module"),
        pytest.param("example..backend", id="empty-module-segment"),
        pytest.param("example:.backend", id="leading-dot-object"),
        pytest.param("example:backend.", id="trailing-dot-object"),
        pytest.param("example:backend..nested", id="empty-object-segment"),
    ],
)
def test_create_args_from_folder_rejects_invalid_backend_reference(tmp_path: Path, backend: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f'[build-system]\nbuild-backend = "{backend}"')
    message = f"build-system.build-backend must use the module or module:object form, got {backend!r}"
    with pytest.raises(ValueError, match=rf"^{re.escape(message)}$"):
        SubprocessFrontend.create_args_from_folder(tmp_path)


@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        pytest.param("example", None, id="module"),
        pytest.param("example:", "", id="empty-object"),
        pytest.param("example:build::", "build", id="trailing-colons"),
    ],
)
def test_create_args_from_folder_backend_object(tmp_path: Path, backend: str, expected: str | None) -> None:
    (tmp_path / "pyproject.toml").write_text(f'[build-system]\nbuild-backend = "{backend}"')
    assert SubprocessFrontend.create_args_from_folder(tmp_path)[2:4] == ("example", expected)


@pytest.mark.parametrize(
    "backend_obj",
    [
        pytest.param("backend", id="attribute"),
        pytest.param("backend:", id="trailing-colon"),
        pytest.param("holder.backend", id="nested"),
        pytest.param("holder.nested.backend", id="deeply-nested"),
    ],
)
def test_backend_obj(tmp_path: Path, backend_obj: str) -> None:
    toml = f"""
        [build-system]
        requires=[]
        build-backend = "build.api:{backend_obj}"
        backend-path=["."]
        """
    api = """
        from types import SimpleNamespace

        class A:
            def get_requires_for_build_sdist(self, config_settings=None):
                return ["a"]

        backend = A()
        holder = SimpleNamespace(backend=backend, nested=SimpleNamespace(backend=backend))
        """
    (tmp_path / "pyproject.toml").write_text(dedent(toml))
    build = tmp_path / "build"
    build.mkdir()
    (build / "__init__.py").write_text("")
    (build / "api.py").write_text(dedent(api))
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])
    result = frontend.get_requires_for_build_sdist()
    assert result.requires == (Requirement("a"),)


@pytest.mark.parametrize("of_type", [pytest.param("wheel", id="wheel"), pytest.param("sdist", id="sdist")])
def test_get_requires_for_build_missing(of_type: str, local_builder: Callable[[str], Path]) -> None:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(local_builder(""))[:-1])
    result = getattr(frontend, f"get_requires_for_build_{of_type}")()
    assert result.requires == ()


@pytest.mark.parametrize("of_type", [pytest.param("sdist", id="sdist"), pytest.param("wheel", id="wheel")])
def test_bad_return_type_get_requires_for_build(of_type: str, local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder(f"def get_requires_for_build_{of_type}(config_settings=None): return 1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        getattr(frontend, f"get_requires_for_build_{of_type}")()

    exc = context.value
    msg = f"'get_requires_for_build_{of_type}' on 'build_tester' returned 1 but expected type 'list of string'"
    assert (exc.exc_msg, exc.exc_type) == (msg, "TypeError")


@pytest.mark.parametrize(
    "of_type",
    [pytest.param("sdist", id="sdist"), pytest.param("wheel", id="wheel"), pytest.param("editable", id="editable")],
)
def test_invalid_requirement_get_requires_for_build(of_type: str, local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder(f"""
        import sys

        def get_requires_for_build_{of_type}(config_settings=None):
            print("hook stdout")
            print("hook stderr", file=sys.stderr)
            return ["wheel", "not a requirement!!"]
        """)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        getattr(frontend, f"get_requires_for_build_{of_type}")()

    exc = context.value
    msg = f"'get_requires_for_build_{of_type}' on 'build_tester' returned invalid requirement 'not a requirement!!'"
    assert (exc.exc_msg, exc.exc_type) == (msg, "ValueError")
    assert "hook stdout" in exc.out
    assert "hook stderr" in exc.err


def test_bad_return_type_build_sdist(local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder("def build_sdist(sdist_directory, config_settings=None): return 1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        frontend.build_sdist(tmp_path)

    exc = context.value
    assert (exc.exc_msg, exc.exc_type) == (
        f"'build_sdist' on 'build_tester' returned 1 but expected type {str!r}",
        "TypeError",
    )


def test_bad_return_type_build_wheel(local_builder: Callable[[str], Path]) -> None:
    txt = "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None): return 1"
    tmp_path = local_builder(txt)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        frontend.build_wheel(tmp_path)

    exc = context.value
    assert (exc.exc_msg, exc.exc_type) == (
        f"'build_wheel' on 'build_tester' returned 1 but expected type {str!r}",
        "TypeError",
    )


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("Path('demo.whl')", id="path"),
        pytest.param("b'demo.whl'", id="bytes"),
        pytest.param("{'demo.whl'}", id="set"),
    ],
)
def test_non_serializable_hook_result(value: str, local_builder: Callable[[str], Path]) -> None:
    root = local_builder(f"""
        import sys
        from pathlib import Path

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            print("hook stdout")
            print("hook stderr", file=sys.stderr)
            if config_settings is None:
                return {value}
            return "demo-1.0-py3-none-any.whl"
        """)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])

    with pytest.raises(BackendFailed) as context:
        frontend.build_wheel(root / "dist")

    exc = context.value
    assert (exc.code, exc.exc_type) == (1, "TypeError")
    assert "not JSON serializable" in exc.exc_msg
    assert "hook stdout" in exc.out
    assert "hook stderr" in exc.err
    assert "TypeError" in exc.err
    result = frontend.build_wheel(root / "dist", config_settings={})
    assert result.wheel.name == "demo-1.0-py3-none-any.whl"


def test_bad_return_type_prepare_metadata_for_build_wheel(local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder("def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None): return 1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(BackendFailed) as context:
        frontend.prepare_metadata_for_build_wheel(tmp_path / "meta")

    exc = context.value
    assert (exc.exc_type, exc.exc_msg) == (
        "TypeError",
        f"'prepare_metadata_for_build_wheel' on 'build_tester' returned 1 but expected type {str!r}",
    )


def test_prepare_metadata_for_build_wheel_meta_is_root(local_builder: Callable[[str], Path]) -> None:
    tmp_path = local_builder("def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None): return 1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(RuntimeError) as context:
        frontend.prepare_metadata_for_build_wheel(tmp_path)

    assert str(context.value) == f"the project root and the metadata directory can't be the same {tmp_path}"


@pytest.mark.parametrize(
    "hook",
    [
        pytest.param("prepare_metadata_for_build_wheel", id="wheel"),
        pytest.param("prepare_metadata_for_build_editable", id="editable"),
    ],
)
@pytest.mark.parametrize(
    "metadata_name", [pytest.param("sandbox", id="directory"), pytest.param("alias", id="symlink")]
)
def test_prepare_metadata_rejects_ancestor_directory(tmp_path: Path, hook: str, metadata_name: str) -> None:
    # The old cleanup can remove the whole ancestor, so keep it inside tmp_path.
    ancestor: Final[Path] = tmp_path / "sandbox"
    root: Final[Path] = ancestor / "project"
    root.mkdir(parents=True)
    source: Final[Path] = root / "build_tester.py"
    source.write_text("source content\n")
    unrelated: Final[Path] = ancestor / "unrelated.txt"
    unrelated.write_text("keep me")
    (tmp_path / "alias").symlink_to(ancestor, target_is_directory=True)
    metadata_directory: Final[Path] = tmp_path / metadata_name
    frontend: Final[SubprocessFrontend] = SubprocessFrontend(root, (root,), "build_tester", None, ())

    with pytest.raises(RuntimeError, match="the metadata directory can't contain the project root"):
        getattr(frontend, hook)(metadata_directory)

    assert source.read_text() == "source content\n"
    assert unrelated.read_text() == "keep me"


@pytest.mark.parametrize(
    "hook",
    [
        pytest.param("prepare_metadata_for_build_wheel", id="wheel"),
        pytest.param("prepare_metadata_for_build_editable", id="editable"),
    ],
)
def test_prepare_metadata_allows_sibling_directory(tmp_path: Path, hook: str) -> None:
    root: Final[Path] = tmp_path / "project"
    root.mkdir()
    source: Final[Path] = root / "build_tester.py"
    source.write_text("")
    metadata_directory: Final[Path] = tmp_path / "project-metadata"
    metadata_directory.mkdir()
    (metadata_directory / "stale.txt").write_text("remove me")
    frontend: Final[SubprocessFrontend] = SubprocessFrontend(root, (root,), "build_tester", None, ())

    assert getattr(frontend, hook)(metadata_directory) is None

    assert source.is_file()
    assert list(metadata_directory.iterdir()) == []


@pytest.mark.parametrize(
    "hook",
    [
        pytest.param("prepare_metadata_for_build_wheel", id="wheel"),
        pytest.param("prepare_metadata_for_build_editable", id="editable"),
    ],
)
@pytest.mark.parametrize(
    "target_name", [pytest.param("missing", id="dangling"), pytest.param("shared", id="directory")]
)
def test_prepare_metadata_replaces_symlink(tmp_path: Path, hook: str, target_name: str) -> None:
    root: Final[Path] = tmp_path / "project"
    root.mkdir()
    (root / "build_tester.py").write_text("")
    shared: Final[Path] = tmp_path / "shared"
    shared.mkdir()
    (shared / "keep.txt").write_text("keep me")
    metadata_directory: Final[Path] = tmp_path / "project-metadata"
    metadata_directory.symlink_to(tmp_path / target_name, target_is_directory=True)

    assert getattr(SubprocessFrontend(root, (root,), "build_tester", None, ()), hook)(metadata_directory) is None

    assert not metadata_directory.is_symlink()
    assert list(metadata_directory.iterdir()) == []
    assert (shared / "keep.txt").read_text() == "keep me"


@pytest.mark.parametrize(
    "hook",
    [
        "build_sdist",
        "build_wheel",
        "build_editable",
        "prepare_metadata_for_build_wheel",
        "prepare_metadata_for_build_editable",
    ],
)
@pytest.mark.parametrize(
    "name",
    [
        pytest.param("", id="empty"),
        pytest.param(".", id="dot"),
        pytest.param("..", id="parent"),
        pytest.param("../outside", id="parent-path"),
        pytest.param("sub/name", id="nested-path"),
        pytest.param("/outside/name", id="absolute-path"),
        pytest.param("name/", id="trailing-separator"),
    ],
)
def test_hook_result_must_be_plain_name(hook: str, name: str, local_builder: Callable[[str], Path]) -> None:
    root = local_builder(f"""
        import sys

        def {hook}(**kwargs):
            print("hook stdout")
            print("hook stderr", file=sys.stderr)
            return {name!r}
        """)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])

    with pytest.raises(BackendFailed) as context:
        getattr(frontend, hook)(root / "output")

    exc = context.value
    assert (exc.exc_type, exc.exc_msg) == (
        "ValueError",
        f"{hook!r} on 'build_tester' returned {name!r} but expected a plain name",
    )
    assert "hook stdout" in exc.out
    assert "hook stderr" in exc.err


def test_no_wheel_prepare_metadata_for_build_wheel(local_builder: Callable[[str], Path]) -> None:
    txt = "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None): return 'out'"
    tmp_path = local_builder(txt)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(RuntimeError, match=r"missing wheel file return by backed *"):
        frontend.metadata_from_built(tmp_path, "wheel")


@pytest.mark.parametrize("target", [pytest.param("wheel", id="wheel"), pytest.param("editable", id="editable")])
def test_metadata_from_built_wheel(
    demo_pkg_inline: Path,
    tmp_path: Path,
    target: Literal["wheel", "editable"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    monkeypatch.chdir(tmp_path)
    result = frontend.metadata_from_built(tmp_path, target)
    assert type(result) is tuple
    path, out, err = result
    assert path == tmp_path / "demo_pkg_inline-1.0.0.dist-info"
    assert {p.name for p in path.iterdir()} == {"top_level.txt", "WHEEL", "RECORD", "METADATA"}
    assert f" build_{target}" in out
    assert not err


@pytest.mark.parametrize("target", [pytest.param("wheel", id="wheel"), pytest.param("editable", id="editable")])
def test_metadata_from_built_removes_stale_files(
    demo_pkg_inline: Path, tmp_path: Path, target: Literal["wheel", "editable"]
) -> None:
    metadata: Final[Path] = tmp_path / "demo_pkg_inline-1.0.0.dist-info"
    metadata.mkdir()
    (metadata / "entry_points.txt").write_text("obsolete entry points")
    (tmp_path / "unrelated.txt").write_text("keep")

    metadata_path, _, _ = SubprocessFrontend(
        *SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1]
    ).metadata_from_built(tmp_path, target)

    assert {entry.name for entry in metadata_path.iterdir()} == {"top_level.txt", "WHEEL", "RECORD", "METADATA"}
    assert (tmp_path / "unrelated.txt").read_text() == "keep"


@pytest.mark.skipif(sys.platform == "win32", reason="Creating symlinks requires privileges")
def test_metadata_from_built_replaces_directory_symlink(
    demo_pkg_inline: Path, tmp_path: Path
) -> None:  # pragma: win32 no cover
    external: Final[Path] = tmp_path / "external"
    external.mkdir()
    (external / "keep.txt").write_text("keep")
    output: Final[Path] = tmp_path / "metadata"
    output.mkdir()
    (output / "demo_pkg_inline-1.0.0.dist-info").symlink_to(external, target_is_directory=True)

    metadata_path, _, _ = SubprocessFrontend(
        *SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1]
    ).metadata_from_built(output, "wheel")

    assert not metadata_path.is_symlink()
    assert (metadata_path / "METADATA").is_file()
    assert {entry.name: entry.read_text() for entry in external.iterdir()} == {"keep.txt": "keep"}


def test_metadata_from_built_only_extracts_top_level_metadata(local_builder: Callable[[str], Path]) -> None:
    root = local_builder("""
        from pathlib import Path
        from zipfile import ZipFile

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            wheel = Path(wheel_directory) / "demo-1-py3-none-any.whl"
            with ZipFile(wheel, "w") as archive:
                archive.writestr("demo/module.py", "")
                archive.writestr("demo/vendor/lib.dist-info/METADATA", "vendored")
                archive.writestr("demo-1.dist-info/METADATA", "demo")
                archive.writestr("demo-1.dist-info/licenses/LICENSE", "license")
                archive.writestr("demo.dist-info.backup/METADATA", "backup")
            return wheel.name
        """)
    output = root / "metadata"

    metadata, _, _ = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1]).metadata_from_built(
        output, "wheel"
    )

    assert metadata == output / "demo-1.dist-info"
    assert {path.relative_to(output): path.read_text() for path in output.rglob("*") if path.is_file()} == {
        Path("demo-1.dist-info/METADATA"): "demo",
        Path("demo-1.dist-info/licenses/LICENSE"): "license",
    }


def test_metadata_from_built_clears_every_dist_info(local_builder: Callable[[str], Path]) -> None:
    root = local_builder("""
        from pathlib import Path
        from zipfile import ZipFile

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            wheel = Path(wheel_directory) / "demo-1-py3-none-any.whl"
            with ZipFile(wheel, "w") as archive:
                archive.writestr("demo-1.dist-info/METADATA", "demo")
                archive.writestr("other-2.dist-info/METADATA", "other")
                archive.writestr("Demo-1.dist-info/RECORD", "record")
                archive.writestr("demo-1.dist-info/WHEEL", "wheel")
            return wheel.name
        """)
    output = root / "metadata"
    for name in ("demo-1.dist-info", "other-2.dist-info"):
        stale = output / name
        stale.mkdir(parents=True)
        (stale / "STALE").write_text("stale")

    metadata, _, _ = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1]).metadata_from_built(
        output, "wheel"
    )

    assert metadata == output / "demo-1.dist-info"
    assert not list(output.rglob("STALE"))
    assert (metadata / "METADATA").read_text() == "demo"
    assert (metadata / "WHEEL").read_text() == "wheel"
    assert (output / "Demo-1.dist-info/RECORD").read_text() == "record"
    assert (output / "other-2.dist-info/METADATA").read_text() == "other"


def test_bad_wheel_metadata_from_built_wheel(local_builder: Callable[[str], Path]) -> None:
    txt = """
    import sys
    from pathlib import Path
    from zipfile import ZipFile

    def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
        path = Path(wheel_directory) / "out"
        with ZipFile(str(path), "w") as zip_file_handler:
            pass
        print(f"created wheel {path}")
        return path.name
    """
    tmp_path = local_builder(txt)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(tmp_path)[:-1])

    with pytest.raises(RuntimeError, match=r"no .dist-info found inside generated wheel*"):
        frontend.metadata_from_built(tmp_path, "wheel")


def test_create_no_pyproject(tmp_path: Path) -> None:
    result = SubprocessFrontend.create_args_from_folder(tmp_path)
    assert type(result) is tuple
    assert len(result) == 6
    assert (result[0], result[1], result[2], result[3]) == (tmp_path, (), "setuptools.build_meta", "__legacy__")
    assert all(isinstance(i, Requirement) for i in result[4])
    assert [str(i) for i in result[4]] == ["setuptools>=40.8.0"]
    assert result[5] is True


def test_backend_get_requires_for_build_editable(demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HAS_REQUIRES_EDITABLE", "1")
    monkeypatch.delenv("REQUIRES_EDITABLE_BAD_RETURN", raising=False)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.get_requires_for_build_editable()
    assert [str(i) for i in result.requires] == ["editables"]
    assert isinstance(result.requires[0], Requirement)
    assert " get_requires_for_build_editable " in result.out
    assert not result.err


def test_backend_get_requires_for_build_editable_miss(demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HAS_REQUIRES_EDITABLE", raising=False)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.get_requires_for_build_editable()
    assert not result.requires
    assert not result.out
    assert not result.err


def test_backend_get_requires_for_build_editable_bad(demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HAS_REQUIRES_EDITABLE", "1")
    monkeypatch.setenv("REQUIRES_EDITABLE_BAD_RETURN", "1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    with pytest.raises(BackendFailed) as context:
        frontend.get_requires_for_build_editable()
    exc = context.value
    assert exc.code is None
    assert not exc.err
    assert " get_requires_for_build_editable " in exc.out
    assert not exc.args
    assert (exc.exc_type, exc.exc_msg) == (
        "TypeError",
        "'get_requires_for_build_editable' on 'build' returned [1] but expected type 'list of string'",
    )


def test_backend_prepare_editable(tmp_path: Path, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HAS_PREPARE_EDITABLE", "1")
    monkeypatch.delenv("PREPARE_EDITABLE_BAD", raising=False)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.prepare_metadata_for_build_editable(tmp_path)
    assert result is not None
    assert result.metadata.name == "demo_pkg_inline-1.0.0.dist-info"
    assert " prepare_metadata_for_build_editable " in result.out
    assert " build_editable " not in result.out
    assert not result.err


def test_backend_prepare_editable_miss(tmp_path: Path, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HAS_PREPARE_EDITABLE", raising=False)
    monkeypatch.delenv("BUILD_EDITABLE_BAD", raising=False)
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    result = frontend.prepare_metadata_for_build_editable(tmp_path)
    assert result is None


def test_backend_prepare_editable_bad(tmp_path: Path, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HAS_PREPARE_EDITABLE", "1")
    monkeypatch.setenv("PREPARE_EDITABLE_BAD", "1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    with pytest.raises(BackendFailed) as context:
        frontend.prepare_metadata_for_build_editable(tmp_path)
    exc = context.value
    assert exc.code is None
    assert not exc.err
    assert " prepare_metadata_for_build_editable " in exc.out
    assert not exc.args
    assert (exc.exc_type, exc.exc_msg) == (
        "TypeError",
        "'prepare_metadata_for_build_editable' on 'build' returned 1 but expected type <class 'str'>",
    )


def test_backend_build_editable(tmp_path: Path, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BUILD_EDITABLE_BAD", raising=False)
    monkeypatch.setenv("HAS_PREPARE_EDITABLE", "1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    meta = tmp_path / "meta"
    res = frontend.prepare_metadata_for_build_editable(meta)
    assert res is not None
    metadata = res.metadata
    assert metadata is not None
    assert metadata.name == "demo_pkg_inline-1.0.0.dist-info"
    result = frontend.build_editable(tmp_path, metadata_directory=meta)
    assert result.wheel.name == "demo_pkg_inline-1.0.0-py3-none-any.whl"
    assert " build_editable " in result.out
    assert not result.err


def test_backend_build_wheel(tmp_path: Path, demo_pkg_inline: Path) -> None:
    result = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1]).build_wheel(tmp_path)
    assert result.wheel.name == "demo_pkg_inline-1.0.0-py3-none-any.whl"
    assert " build_wheel " in result.out
    assert not result.err


def test_backend_build_wheel_with_only_directory(tmp_path: Path, demo_pkg_inline: Path) -> None:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    filename, _, err = frontend.send_cmd("build_wheel", wheel_directory=str(tmp_path))

    assert (filename, (tmp_path / str(filename)).is_file(), err) == (
        "demo_pkg_inline-1.0.0-py3-none-any.whl",
        True,
        "",
    )


def test_backend_build_editable_bad(tmp_path: Path, demo_pkg_inline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUILD_EDITABLE_BAD", "1")
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(demo_pkg_inline)[:-1])
    with pytest.raises(BackendFailed) as context:
        frontend.build_editable(tmp_path)
    exc = context.value
    assert exc.code is None
    assert not exc.err
    assert " build_editable " in exc.out
    assert not exc.args
    assert (exc.exc_type, exc.exc_msg) == (
        "TypeError",
        "'build_editable' on 'build' returned 1 but expected type <class 'str'>",
    )


def test_backend_failed_str_repr() -> None:
    exc = BackendFailed({"code": 1, "exc_type": "TypeError", "exc_msg": "bad"}, "out", "err")
    assert str(exc) == "packaging backend failed (code=1), with TypeError: bad\nerrout"
    assert repr(exc) == ("BackendFailed(result=dict(code=1, exc_type='TypeError',exc_msg='bad'), out='out', err='err')")

    exc = BackendFailed({"code": None, "exc_type": "ValueError", "exc_msg": "missing"}, "", "")
    assert str(exc) == "packaging backend failed, with ValueError: missing"
    assert exc.code is None

    exc = BackendFailed({}, "", "")
    assert (exc.code, exc.exc_type, exc.exc_msg) == (-2, "missing Exception type", "missing Exception message")
    assert str(exc) == "packaging backend failed (code=-2), with missing Exception type: missing Exception message"

    exc = BackendFailed({"code": 2, "exc_type": "RuntimeError", "exc_msg": "line1\nline2"}, "", "")
    assert str(exc) == "packaging backend failed (code=2), with RuntimeError: line1\nline2"

    exc = BackendFailed({"code": 3, "exc_type": "Error", "exc_msg": "msg"}, "out\n", "err\n")
    assert str(exc) == "packaging backend failed (code=3), with Error: msg\nerr\nout"


@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
@pytest.mark.parametrize(
    "result",
    [
        pytest.param({}, id="empty"),
        pytest.param({"code": None}, id="no-code"),
        pytest.param({"code": 1, "exc_type": "TypeError", "exc_msg": "bad"}, id="typed"),
    ],
)
def test_backend_failed_pickle(protocol: int, result: dict[str, int | str | None]) -> None:
    exc = BackendFailed(result, "backend stdout", "backend stderr")
    exc.add_note("building a wheel")
    restored = pickle.loads(  # ruff:ignore[suspicious-pickle-usage]  # round-trips the exception through pickle
        pickle.dumps(exc, protocol=protocol)
    )

    assert type(restored) is BackendFailed
    assert restored.args == exc.args == ()
    assert restored.__dict__ == exc.__dict__
    assert str(restored) == str(exc)
    assert repr(restored) == repr(exc)


def test_backend_failed_process_pool(local_builder: Callable[[str], Path]) -> None:
    root = local_builder("""
        import sys

        def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
            print("backend stdout")
            print("backend stderr", file=sys.stderr)
            raise RuntimeError("build failed")
        """)
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as executor:
        future = executor.submit(_build_wheel_in_process, root)
        with pytest.raises(BackendFailed) as context:
            future.result(timeout=30)
    exc = context.value
    assert (exc.args, exc.code, exc.exc_type, exc.exc_msg) == ((), 1, "RuntimeError", "build failed")
    assert "backend stdout" in exc.out
    assert "backend stderr" in exc.err


def _build_wheel_in_process(root: Path) -> str:
    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(root)[:-1])
    return str(frontend.build_wheel(root / "dist").wheel)
