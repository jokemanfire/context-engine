"""Errors that callers must handle, not swallow."""


class ProtectionError(RuntimeError):
    """Protected context (skills, rules, code blocks) would be altered or lost.

    Raised by the assembler in strict mode and by compressors when the verbatim
    content cannot fit the requested budget. Never downgrade this to a warning
    at the point where a model is about to be called.
    """
