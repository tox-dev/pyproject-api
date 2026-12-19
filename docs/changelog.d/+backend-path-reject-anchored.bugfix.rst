On Windows, ``create_args_from_folder`` now rejects rooted and drive-relative ``build-system.backend-path`` entries
such as ``/build``, ``\build`` and ``C:build`` even when they resolve inside the project.
