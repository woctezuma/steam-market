import pytest

from tests.helpers import setup_environment, teardown_environment


def pytest_configure(config: pytest.Config) -> None:
    del config
    setup_environment()


def pytest_unconfigure(config: pytest.Config) -> None:
    del config
    teardown_environment()
