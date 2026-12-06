Import the build backend the project names, even when its module shares a name with one of pyproject-api's own files,
such as an in-tree ``_backend.py``; the backend process no longer puts the ``pyproject_api`` package folder first on
``sys.path``.
