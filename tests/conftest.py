"""Shared fixtures. Network access is disabled for every test (pytest-socket, see pyproject)."""

from __future__ import annotations

import pytest

from knotrail.domains.synthetic import Universe, generate_universe


@pytest.fixture(scope="session")
def universe() -> Universe:
    return generate_universe(20261214)
