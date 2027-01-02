from __future__ import annotations

__lazy_modules__ = ["concurrent.futures", "json", "subprocess"]

import json
import os
import sys
from concurrent.futures import Future
from contextlib import contextmanager
from subprocess import PIPE, Popen  # ruff:ignore[suspicious-subprocess-import]  # the backend is spawned with a fixed argv, no shell
from threading import Thread
from typing import TYPE_CHECKING, Any, Final

from ._frontend import CmdStatus, Frontend

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from packaging.requirements import Requirement


class SubprocessFrontend(Frontend):
    """
    A frontend that creates fresh subprocess at every call to communicate with the backend.

    :ivar executable: the interpreter that runs the backend in a subprocess
    """

    def __init__(
        self,
        root: Path,
        backend_paths: tuple[Path, ...],
        backend_module: str,
        backend_obj: str | None,
        requires: tuple[Requirement, ...],
    ) -> None:
        """
        Create a subprocess frontend.

        :param root: the root path to the built project
        :param backend_paths: paths that are available on the python path for the backend
        :param backend_module: module where the backend is located
        :param backend_obj: object within the backend module identifying the backend
        :param requires: seed requirements for the backend
        """
        super().__init__(root, backend_paths, backend_module, backend_obj, requires, reuse_backend=False)
        self.executable = sys.executable

    @contextmanager
    def _send_msg(self, cmd: str, result_file: Path, msg: str) -> Generator[SubprocessCmdStatus, None, None]:  # ruff:ignore[unused-method-parameter]  # mirrors the Frontend._send_msg signature
        env = os.environ.copy()
        # PYTHONPATH would split a backend path at its own path-list separator, so the backend script reads a JSON list
        env["_PYPROJECT_API_BACKEND_PATH"] = json.dumps([str(i) for i in self._backend_paths])
        with Popen(  # ruff:ignore[subprocess-without-shell-equals-true]  # fixed argv, no shell
            args=[self.executable, *self.backend_args],
            stdout=PIPE,
            stderr=PIPE,
            stdin=PIPE,
            universal_newlines=True,
            # the backend inherits this override, None leaves both sides on the locale encoding
            encoding=os.environ.get("PYTHONIOENCODING", "").partition(":")[0] or None,
            errors="backslashreplace",
            cwd=self._root,
            env=env,
        ) as process:
            status: Final[SubprocessCmdStatus] = SubprocessCmdStatus(process, f"{os.linesep}{msg}{os.linesep}")
            try:
                yield status
            finally:
                process.kill()
                status.join()

    def send_cmd(
        self,
        cmd: str,
        **kwargs: Any,  # simplint: ignore[imprecise-annotation]  # generic backend command transport
    ) -> tuple[Any, str, str]:  # simplint: ignore[imprecise-annotation]  # public transport type
        """
        Send a command to the backend.

        :param cmd: the command to send
        :param kwargs: keyword arguments to the backend
        :returns: a tuple of: backend response, standard output text, standard error text
        """
        return self._send(cmd, **kwargs)


class SubprocessCmdStatus(CmdStatus, Thread):  # simplint: ignore[unexported-public-name]  # internal worker status
    def __init__(self, process: Popen[str], msg: str | None = None) -> None:
        super().__init__()
        self.process = process
        self._msg = msg
        self._out_err: Future[tuple[str, str]] = Future()
        self.start()

    @property
    def done(self) -> bool:
        # A return code can be available before communicate() has collected the output.
        return self._out_err.done()

    def run(self) -> None:
        try:
            output = self.process.communicate(input=self._msg)
        except BaseException as exc:  # ruff:ignore[catch-exception-or-base-exception]  # forward worker failures to the waiting frontend
            self._out_err.set_exception(exc)
        else:
            self._out_err.set_result(output)

    def out_err(self) -> tuple[str, str]:
        return self._out_err.result()


__all__ = [
    "SubprocessFrontend",
]
