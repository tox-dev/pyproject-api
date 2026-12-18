If a ``get_requires_for_build_*`` hook returns a string that is not a valid requirement, the frontend now raises
``BackendFailed`` with the backend output attached, instead of letting ``InvalidRequirement`` escape.
