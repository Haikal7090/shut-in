"""Shared pytest configuration for the ``shutin_agent`` test suite.

Registers the same Hypothesis profile as ``core/tests`` (``max_examples=100``, no deadline), so the
agent's property tests meet the design minimum of 100 examples. ``agent/tests/`` deliberately has
no ``__init__.py``: its modules then never collide with the ``tests`` package under ``core/`` when
both suites run in one pytest session.

Mark every async test with ``@pytest.mark.asyncio``. ``asyncio_mode = "auto"`` in
``agent/pyproject.toml`` applies only when pytest reads that file; a combined run such as
``pytest core/tests agent/tests`` from the repository root picks up ``core/pyproject.toml``
instead, where unmarked async tests fail with "async def functions are not natively supported".
"""

from hypothesis import settings

settings.register_profile("shutin", max_examples=100, deadline=None)
settings.load_profile("shutin")
