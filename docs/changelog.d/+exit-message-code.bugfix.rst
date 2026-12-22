When a backend calls ``sys.exit`` with a message, ``BackendFailed.code`` is now ``1``, the status Python exits with.
Previously it held the message.
