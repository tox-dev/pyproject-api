If a ``get_requires_for_build_*`` hook returns a list with an invalid requirement, the frontend now raises
``BackendFailed`` with the backend output attached. Previously, callers got ``InvalidRequirement`` without that output.
