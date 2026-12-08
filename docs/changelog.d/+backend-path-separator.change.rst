The backend reads ``backend-path`` directories from its own ``sys.path`` rather than ``PYTHONPATH``, as pip and build
load in-tree backends, so processes the backend starts no longer inherit them.
