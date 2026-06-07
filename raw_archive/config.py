"""
Configuration dataclass for Raw Archive.

Adapt to your own config system (Pydantic, dataclass, dict, YAML, etc.).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RawArchiveConfig:
    # Master switches
    auto_index_enabled: bool = False
    auto_inject_enabled: bool = False

    # FTS search
    max_candidates: int = 20

    # Injection
    max_injected: int = 2
    min_relevance_score: float = 0.70

    # Centered context window: how many exchanges around the hit to read
    context_turns_before: int = 5
    context_turns_after: int = 5

    # Indexing
    max_indexed_chars: int = 4000

    # Output size cap
    max_context_chars: int = 7000

    # Debug log retention
    debug_retention_days: int = 7

    # Prompt version tag (bump when you change DS prompts)
    prompt_version: str = "raw-archive-v1"
