"""SHUT-IN core: deterministic physics and statistics for the Utah FORGE 16A(78)-32 replay.

Physics and statistics modules are pure functions over arrays and Pydantic models: no I/O and
no hidden globals. File parsing lives only in :mod:`shutin_core.ingest`. Every number shown to
the user is computed here and reaches the UI through the API or an MCP tool, never from an LLM.
"""

__version__ = "0.1.0"
