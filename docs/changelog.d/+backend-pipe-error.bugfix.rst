``SubprocessFrontend`` now raises the original exception if communication with the build backend fails.
Previously, the caller could wait forever.
