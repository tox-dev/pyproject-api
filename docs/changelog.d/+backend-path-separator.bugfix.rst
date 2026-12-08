Keep an in-tree ``backend-path`` directory importable when its name holds the path-list separator, ``;`` on Windows
and ``:`` elsewhere. The backend now reads these directories from its own ``sys.path`` rather than ``PYTHONPATH``, as
pip and build load in-tree backends, so processes the backend starts no longer inherit them.
