Raise ``BackendFailed`` with the captured backend output when a backend response file is truncated, undecodable, or not a JSON object instead of letting ``json.load`` fail unhandled.
