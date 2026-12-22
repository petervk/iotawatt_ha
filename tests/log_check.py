"""Fail a test that logs a warning or error it did not say it expects.

A passing test used to hide warnings: Home Assistant warned about the VARh
sensors in several tests and nobody saw it.

Counted: WARNING and higher from this integration and from Home Assistant.
Other libraries are not counted. A test that causes a message on purpose marks
it with a regular expression that is searched for in the message:

    @pytest.mark.expect_log("Authentication failed while fetching")
"""

from collections.abc import Iterator
import logging
import re

import pytest

_CHECKED = ("custom_components.iotawatt", "homeassistant")
# (logger, pattern for the start of the message) that every test may log.
_ALWAYS_ALLOWED = (
    (
        "homeassistant.loader",
        r"We found a custom integration iotawatt which has not been tested",
    ),
    # A test can end while Home Assistant is still loading its own platforms.
    # Whether it does depends on timing, so it would fail tests at random.
    (
        "homeassistant.core",
        r"Task <Task .*coro=<_async_process_integration_platforms_for_component\(\)"
        r".* was still running after",
    ),
)

# Home Assistant 2026.11 logs an error when the device stops answering; newer
# versions do not. For tests that make the device unreachable.
EXPECT_UNREACHABLE = pytest.mark.expect_log(
    r"Error fetching .+ data: The IoTaWatt does not answer"
)


class _Collector(logging.Handler):
    """Keep the warnings, whatever a test does with caplog."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _counts(record: logging.LogRecord) -> bool:
    if not any(
        record.name == name or record.name.startswith(f"{name}.") for name in _CHECKED
    ):
        return False
    return not any(
        record.name == name and re.match(start, record.getMessage())
        for name, start in _ALWAYS_ALLOWED
    )


@pytest.fixture(autouse=True)
def fail_on_unexpected_log(request: pytest.FixtureRequest) -> Iterator[None]:
    """Check the messages after the test and everything it set up is done."""
    expected = [
        re.compile(pattern)
        for mark in request.node.iter_markers("expect_log")
        for pattern in mark.args
    ]
    for pattern in expected:
        if pattern.search(""):
            pytest.fail(f"expect_log({pattern.pattern!r}) would allow any message")

    collector = _Collector()
    logging.getLogger().addHandler(collector)
    yield
    logging.getLogger().removeHandler(collector)

    unexpected = [
        f"{record.levelname} {record.name}: {record.getMessage()}"
        for record in collector.records
        if _counts(record)
        and not any(pattern.search(record.getMessage()) for pattern in expected)
    ]
    if unexpected:
        pytest.fail(
            "Unexpected log messages (see tests/log_check.py):\n"
            + "\n".join(unexpected),
            pytrace=False,
        )
