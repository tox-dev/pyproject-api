from __future__ import annotations  # ruff:ignore[undocumented-public-module]  # entry point for python -m, not an importable API

__lazy_modules__ = [
    "argparse",
    "pathlib",
    f"{__spec__.parent}._via_fresh_subprocess",  # ty: ignore[unresolved-attribute]  # imported modules have a spec
]

import argparse
import os
import pathlib
import sys
from typing import TYPE_CHECKING

from ._via_fresh_subprocess import SubprocessFrontend

if TYPE_CHECKING:
    from ._frontend import EditableResult, SdistResult, WheelResult


def main_parser() -> argparse.ArgumentParser:  # simplint: ignore[unexported-public-name]  # CLI parser is internal
    parser = argparse.ArgumentParser(
        description=(
            "A pyproject.toml-based build frontend. "
            "This is mainly useful for debugging PEP-517 backends. "
            "This frontend will not do things like install required build dependencies."
        ),
    )
    parser.add_argument(
        "srcdir",
        type=pathlib.Path,
        nargs="?",
        default=pathlib.Path.cwd(),
        help="source directory (defaults to current directory)",
    )
    parser.add_argument(
        "--sdist",
        "-s",
        dest="distributions",
        action="append_const",
        const="sdist",
        default=[],
        help="build a source distribution",
    )
    parser.add_argument(
        "--wheel",
        "-w",
        dest="distributions",
        action="append_const",
        const="wheel",
        help="build a wheel distribution",
    )
    parser.add_argument(
        "--editable",
        "-e",
        dest="distributions",
        action="append_const",
        const="editable",
        help="build an editable wheel distribution",
    )
    parser.add_argument(
        "--outdir",
        "-o",
        type=pathlib.Path,
        help=f"output directory (defaults to {{srcdir}}{os.sep}dist)",
    )
    parser.add_argument(
        "-C",
        "--config-setting",
        action="append",
        type=_parse_config_setting,
        default=[],
        metavar="KEY=VALUE",
        help="pass a setting to the backend (repeat for multiple values)",
    )
    return parser


def _parse_config_setting(setting: str) -> tuple[str, str]:
    key, separator, value = setting.partition("=")
    if not separator or not key:
        msg = "expected a config setting in the form KEY=VALUE"
        raise argparse.ArgumentTypeError(msg)
    return key, value


def main(argv: list[str]) -> None:  # simplint: ignore[unexported-public-name]  # CLI entry point is not library API
    class Options(argparse.Namespace):
        srcdir: pathlib.Path
        outdir: pathlib.Path | None
        distributions: list[str]
        config_setting: list[tuple[str, str]]

    parser = main_parser()
    args = parser.parse_args(argv, namespace=Options())
    if not args.srcdir.is_dir():
        # Otherwise a missing directory is created and built as an empty legacy project, and a file fails later.
        reason = "does not exist" if not args.srcdir.exists() else "is not a directory"
        parser.error(f"source directory {str(args.srcdir)!r} {reason}")

    outdir = (args.outdir or args.srcdir / "dist").absolute()
    # we intentionally do not build editable distributions by default
    distributions = args.distributions or ["sdist", "wheel"]

    settings = _config_settings(args.config_setting)

    frontend = SubprocessFrontend(*SubprocessFrontend.create_args_from_folder(args.srcdir)[:-1])
    res: SdistResult | WheelResult | EditableResult

    if "sdist" in distributions:
        print("Building sdist...")  # ruff:ignore[print]  # CLI output for the user
        res = frontend.build_sdist(outdir, config_settings=settings)
        print(res.out)  # ruff:ignore[print]  # CLI output for the user
        print(res.err, file=sys.stderr)  # ruff:ignore[print]  # CLI output for the user

    if "wheel" in distributions:
        print("Building wheel...")  # ruff:ignore[print]  # CLI output for the user
        res = frontend.build_wheel(outdir, config_settings=settings)
        print(res.out)  # ruff:ignore[print]  # CLI output for the user
        print(res.err, file=sys.stderr)  # ruff:ignore[print]  # CLI output for the user

    if "editable" in distributions:
        print("Building editable wheel...")  # ruff:ignore[print]  # CLI output for the user
        res = frontend.build_editable(outdir, config_settings=settings)
        print(res.out)  # ruff:ignore[print]  # CLI output for the user
        print(res.err, file=sys.stderr)  # ruff:ignore[print]  # CLI output for the user


def _config_settings(pairs: list[tuple[str, str]]) -> dict[str, str | list[str]] | None:
    settings: dict[str, str | list[str]] = {}
    for key, value in pairs:
        if (previous := settings.get(key)) is None:
            settings[key] = value
        elif isinstance(previous, str):
            settings[key] = [previous, value]
        else:
            previous.append(value)
    return settings or None


if __name__ == "__main__":
    main(sys.argv[1:])
