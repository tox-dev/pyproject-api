``python -m pyproject_api`` now exits with status 2 if the source path is missing or points to a file.
Previously, a typo could create a directory and build an empty ``unknown-0.0.0`` distribution.
