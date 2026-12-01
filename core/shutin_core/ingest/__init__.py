"""Offline ingest of the raw GDR sources into Pydantic models.

This subpackage is the only part of ``shutin_core`` that understands source file formats
(Liberty ``.FPA`` telemetry from GDR 1379, the GES ``.xlsx`` catalogue from GDR 1558). Parsers
take text or cell rows rather than paths, convert source clocks to UTC with an explicit offset,
and do no physics.
"""
