from __future__ import annotations

import json
from pathlib import Path
from shutil import copytree
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

import pyproject_api.__main__
from pyproject_api import EditableResult, SdistResult, WheelResult

if TYPE_CHECKING:
    import pytest_mock


@pytest.mark.parametrize("distribution", ["sdist", "wheel", "editable"])
def test_cli_forwards_config_settings(tmp_path: Path, distribution: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        dedent("""
            [build-system]
            requires = []
            build-backend = "example_backend"
            backend-path = ["."]
        """),
        encoding="utf-8",
    )
    (tmp_path / "example_backend.py").write_text(
        dedent(f"""
            import json
            from pathlib import Path

            def build_{distribution}(config_settings: dict[str, str | list[str]], **kwargs: str | None) -> str:
                artifact = Path(kwargs.get("wheel_directory") or kwargs["sdist_directory"]) / "config.json"
                artifact.write_text(json.dumps(config_settings), encoding="utf-8")
                return artifact.name
        """),
        encoding="utf-8",
    )

    pyproject_api.__main__.main([
        str(tmp_path),
        f"--{distribution}",
        "-C",
        "mode=first",
        "--config-setting=mode=second=value",
        "-Cmode=",
        "-Cformat=example",
    ])
    settings = json.loads((tmp_path / "dist" / "config.json").read_text(encoding="utf-8"))
    assert settings == {"mode": ["first", "second=value", ""], "format": "example"}


@pytest.mark.parametrize("setting", ["missing-value", "=missing-key"])
def test_cli_rejects_invalid_config_settings(setting: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        pyproject_api.__main__.main(["-C", setting])

    assert exc_info.value.code == 2
    assert "expected a config setting in the form KEY=VALUE" in capsys.readouterr().err


def test_cli_rejects_missing_source_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing"

    with pytest.raises(SystemExit) as exc_info:
        pyproject_api.__main__.main([str(missing), "--wheel"])

    assert exc_info.value.code == 2
    assert "does not exist" in capsys.readouterr().err
    assert not missing.exists()


def test_cli_rejects_source_directory_that_is_a_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "pyproject.toml"
    source.touch()

    with pytest.raises(SystemExit) as exc_info:
        pyproject_api.__main__.main([str(source), "--wheel"])

    assert exc_info.value.code == 2
    assert "is not a directory" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("distribution", "filename"),
    [
        pytest.param("--sdist", "demo_pkg_inline-1.0.0.tar.gz", id="sdist"),
        pytest.param("--wheel", "demo_pkg_inline-1.0.0-py3-none-any.whl", id="wheel"),
        pytest.param("--editable", "demo_pkg_inline-1.0.0-py3-none-any.whl", id="editable"),
    ],
)
@pytest.mark.parametrize(
    ("outdir_args", "outdir"),
    [
        pytest.param([], "project/dist", id="default-outdir"),
        pytest.param(["--outdir", "artifacts"], "artifacts", id="relative-outdir"),
    ],
)
def test_cli_build_relative_to_caller(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    distribution: str,
    filename: str,
    outdir_args: list[str],
    outdir: str,
) -> None:
    copytree(Path(__file__).parent / "demo_pkg_inline", tmp_path / "project")
    monkeypatch.chdir(tmp_path)

    pyproject_api.__main__.main(["project", distribution, *outdir_args])

    assert (tmp_path / outdir / filename).is_file()


@pytest.mark.parametrize(
    ("cli_args", "srcdir", "outdir", "hooks"),
    [
        pytest.param([], Path.cwd(), Path.cwd() / "dist", ["build_sdist", "build_wheel"], id="default"),
        pytest.param(
            ["src"], Path("src"), Path("src").absolute() / "dist", ["build_sdist", "build_wheel"], id="srcdir"
        ),
        pytest.param(["-o", "out"], Path.cwd(), Path("out").absolute(), ["build_sdist", "build_wheel"], id="outdir"),
        pytest.param(["-s"], Path.cwd(), Path.cwd() / "dist", ["build_sdist"], id="sdist"),
        pytest.param(["-w"], Path.cwd(), Path.cwd() / "dist", ["build_wheel"], id="wheel"),
        pytest.param(["-e"], Path.cwd(), Path.cwd() / "dist", ["build_editable"], id="editable"),
        pytest.param(["-s", "-w"], Path.cwd(), Path.cwd() / "dist", ["build_sdist", "build_wheel"], id="sdist-wheel"),
    ],
)
def test_parse_args(
    mocker: pytest_mock.MockerFixture,
    capsys: pytest.CaptureFixture[str],
    cli_args: list[str],
    srcdir: Path,
    outdir: Path,
    hooks: list[str],
) -> None:
    subprocess_frontend = mocker.patch("pyproject_api.__main__.SubprocessFrontend", autospec=True)
    subprocess_frontend.create_args_from_folder.return_value = (srcdir, (), "foo.bar", "baz", (), True)
    subprocess_frontend.return_value.build_sdist.return_value = SdistResult(
        sdist=outdir / "foo.whl",
        out="sdist out",
        err="sdist err",
    )
    subprocess_frontend.return_value.build_wheel.return_value = WheelResult(
        wheel=outdir / "foo.whl",
        out="wheel out",
        err="wheel err",
    )
    subprocess_frontend.return_value.build_editable.return_value = EditableResult(
        wheel=outdir / "foo.whl",
        out="editable wheel out",
        err="editable wheel err",
    )

    pyproject_api.__main__.main(cli_args)

    subprocess_frontend.create_args_from_folder.assert_called_once_with(srcdir)
    captured = capsys.readouterr()
    frontend = subprocess_frontend.return_value
    banners = {
        "build_sdist": ("Building sdist...", "sdist out", "sdist err"),
        "build_wheel": ("Building wheel...", "wheel out", "wheel err"),
        "build_editable": ("Building editable wheel...", "editable wheel out", "editable wheel err"),
    }
    for hook in hooks:
        banner, out, err = banners[hook]
        assert banner in captured.out
        assert out in captured.out
        assert err in captured.err
        getattr(frontend, hook).assert_called_once_with(outdir, config_settings=None)
    assert {hook for hook in banners if getattr(frontend, hook).called} == set(hooks)
