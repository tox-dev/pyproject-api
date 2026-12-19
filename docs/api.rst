
API
+++

.. currentmodule:: pyproject_api

.. data:: __version__

   The semantic version of the project.

Frontend
--------
.. autoclass:: Frontend

Build and metadata directory arguments may be relative to the caller's current
working directory. They are passed to the backend as absolute paths, since the
backend runs from the project directory. Result paths retain the spelling of the
directory argument. Configuration settings and generic command arguments are
passed through unchanged.

Metadata preparation replaces a symlink used as the output directory with a real directory, leaving the link target
untouched. Dangling links are replaced too. Paths resolving to the project root or one of its ancestors are still
rejected before cleanup.

Metadata preparation clears the output directory before calling the metadata hook. If cleanup fails, the filesystem
error propagates and the hook is not called. When extracting metadata from a built wheel, cleanup errors stop extraction
after the wheel has been built.

.. autoclass:: OptionalHooks

Exceptions
----------

Backend failed
~~~~~~~~~~~~~~
.. autoclass:: BackendFailed

Results
-------

Build source distribution requires
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
.. autoclass:: RequiresBuildSdistResult

Build wheel requires
~~~~~~~~~~~~~~~~~~~~
.. autoclass:: RequiresBuildWheelResult

Editable requires
~~~~~~~~~~~~~~~~~
.. autoclass:: RequiresBuildEditableResult

Wheel metadata
~~~~~~~~~~~~~~
.. autoclass:: MetadataForBuildWheelResult

Editable metadata
~~~~~~~~~~~~~~~~~
.. autoclass:: MetadataForBuildEditableResult

Source distribution
~~~~~~~~~~~~~~~~~~~
.. autoclass:: SdistResult

Editable
~~~~~~~~
.. autoclass:: EditableResult

Wheel
~~~~~
.. autoclass:: WheelResult

Fresh subprocess frontend
-------------------------
.. autoclass:: SubprocessFrontend

If communication with the backend fails, :class:`SubprocessFrontend` closes the pipes, waits for the child process to
exit and raises the original exception. If the backend reports a failure or its response file is missing or cannot
be decoded as a JSON object, :class:`SubprocessFrontend` raises :class:`BackendFailed`. Its ``out`` and ``err``
attributes contain the backend's standard output and standard error.

For an in-tree backend, :class:`SubprocessFrontend` puts the directories in ``build-system.backend-path`` at the front
of the backend's ``sys.path``, in the order listed. The caller's ``PYTHONPATH`` stays unchanged.

Each entry must be relative to the project root and resolve inside the project. On Windows, use ``_build``
instead of ``C:_build``, ``\_build`` or ``/_build``, even if those paths point to the same directory.

For example, with ``backend-path = ["_build"]``, the backend can import ``_build/helper.py`` as ``helper`` even if
``PYTHONPATH`` contains another ``helper.py``. A new Python interpreter that the backend starts inherits ``PYTHONPATH``
by default, but it does not inherit the backend's changes to ``sys.path``. To use the backend's helper there,
call ``sys.path.insert(0, build_dir)`` in the child before importing ``helper``, where ``build_dir`` is the absolute path
to ``_build``.
