``create_args_from_folder`` now raises ``ValueError`` if ``build-backend`` omits the module or includes text after a
second colon, as in ``example:build:extra``. Trailing colons remain valid.
