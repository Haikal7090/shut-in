"""SHUT-IN FastAPI adapter over ``shutin_core``.

A thin layer: it validates inputs, calls core functions through the loaded
:class:`~shutin_core.repository.StageRepository`, and serializes Pydantic results. It does no
physics arithmetic. Build the app with :func:`shutin_api.main.create_app`.
"""

__version__ = "0.1.0"
