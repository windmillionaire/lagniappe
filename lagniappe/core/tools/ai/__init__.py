"""Explicit startup entry point for AI services.

Import feature operations from their owning modules. Keeping this package free
of eager workflow imports lets shared policy and contracts load independently.
"""


def initialize() -> None:
    """Preload AI modules and tool schemas while deferring shared GenAI client construction."""
    from . import core

    _ = core.ai_model


__all__ = ["initialize"]
