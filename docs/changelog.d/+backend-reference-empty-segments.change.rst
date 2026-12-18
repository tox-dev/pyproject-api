``create_args_from_folder`` now raises ``ValueError`` if ``build-backend`` has an empty dotted segment, as in
``example:.backend``. Such a reference cannot be imported or looked up, and previously failed only while starting the
backend.
