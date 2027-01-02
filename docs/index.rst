``pyproject-api``
=================

``pyproject-api`` aims to abstract away interaction with ``pyproject.toml`` style projects in a flexible way.

.. toctree::
   :hidden:

   self
   api
   contributing
   changelog

Debug a build with backend settings
-----------------------------------

Run ``python -m pyproject_api`` in the project directory or pass an existing directory as the source path.

Install the project's build dependencies first. To pass settings to the build backend, use ``-C KEY=VALUE`` or
``--config-setting KEY=VALUE``. The backend decides which settings it accepts.

.. code-block:: console

   $ python -m pyproject_api --wheel -C mode=debug -C flag=first -C flag=second

The backend receives ``{"mode": "debug", "flag": ["first", "second"]}`` in ``config_settings``. Repeated values keep
their order. The same settings apply to every distribution you select.
