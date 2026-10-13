"""
AI package. The analyst and its providers. Read-only by design:
nothing in this package can place, modify, or close a trade.

`call_ai` is the entry point. `call_gemini` is still exported because
it is a named provider rather than the default one, but calling it
directly skips the fallback and the provider reporting.
"""

from ai.analyst import (
    review,
    build_prompt,
    call_ai,
    call_gemini,
    parse_response,
    provider_status,
    vetoes,
    SYSTEM_INSTRUCTION,
    OUTPUT_CONTRACT,
)

__all__ = [
    "review",
    "build_prompt",
    "call_ai",
    "call_gemini",
    "parse_response",
    "provider_status",
    "vetoes",
    "SYSTEM_INSTRUCTION",
    "OUTPUT_CONTRACT",
]