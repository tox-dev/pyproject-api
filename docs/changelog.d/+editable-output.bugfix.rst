``python -m pyproject_api --wheel --editable`` now keeps both wheels and writes the editable one to the ``editable``
subdirectory of the output directory. Previously the editable wheel overwrote the regular one when the backend gave both
the same filename.
