"""Test the check that fails a test on an unexpected warning (tests/log_check.py).

Each case runs a small throwaway test session that uses the check.
"""

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

LOG_CHECK = Path(__file__).with_name("log_check.py")


def _run(pytester: pytest.Pytester, test_file: str) -> pytest.RunResult:
    pytester.makeconftest(LOG_CHECK.read_text(encoding="utf-8"))
    pytester.makeini(
        "[pytest]\nasyncio_mode = auto\nmarkers =\n    expect_log: expected log message"
    )
    pytester.makepyfile("import logging\nimport pytest\n" + test_file)
    # Same as pytest.ini: respx must not load before Home Assistant does.
    return pytester.runpytest_subprocess("-p", "no:respx")


@pytest.mark.parametrize(
    ("logger", "level"),
    [
        ("custom_components.iotawatt.sensor", "warning"),
        ("custom_components.iotawatt", "error"),
        ("homeassistant.components.sensor", "warning"),
    ],
)
def test_unexpected_message_fails_and_is_shown(
    pytester: pytest.Pytester, logger: str, level: str
) -> None:
    """An unexpected warning or error fails the test and is printed."""
    result = _run(
        pytester,
        f"""
def test_one():
    logging.getLogger("{logger}").{level}("something %s", "odd")
""",
    )

    assert result.ret != 0
    result.stdout.fnmatch_lines([f"*{level.upper()} {logger}: something odd*"])


def test_expected_message_passes(pytester: pytest.Pytester) -> None:
    """A marked message is allowed, but only that one."""
    result = _run(
        pytester,
        """
LOG = logging.getLogger("custom_components.iotawatt.sensor")

@pytest.mark.expect_log(r"reading -\\d+ ignored", "second kind")
def test_expected():
    LOG.warning("reading %s ignored", -5)
    LOG.error("the second kind")

@pytest.mark.expect_log("reading")
def test_expected_and_another():
    LOG.warning("reading ignored")
    LOG.warning("something else")
""",
    )

    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*sensor: something else*"])


def test_messages_that_do_not_count(pytester: pytest.Pytester) -> None:
    """Debug and info lines, other libraries and the loader notice pass."""
    result = _run(
        pytester,
        """
def test_one():
    logging.getLogger("custom_components.iotawatt").info("fine")
    logging.getLogger("asyncio").warning("Executing <Task> took 0.2 seconds")
    logging.getLogger("iotawattpy.iotawatt").warning("Nothing to query")
    logging.getLogger("homeassistant.loader").warning(
        "We found a custom integration iotawatt which has not been tested"
    )
""",
    )

    result.assert_outcomes(passed=1)


def test_messages_survive_caplog_clear(pytester: pytest.Pytester) -> None:
    """A test that empties caplog does not hide an earlier warning."""
    result = _run(
        pytester,
        """
def test_one(caplog):
    logging.getLogger("custom_components.iotawatt").warning("early")
    caplog.clear()
""",
    )

    result.assert_outcomes(passed=1, errors=1)


@pytest.mark.parametrize("pattern", ["", ".*"])
def test_a_mark_cannot_allow_everything(
    pytester: pytest.Pytester, pattern: str
) -> None:
    """A pattern that matches any message is refused."""
    result = _run(
        pytester,
        f"""
@pytest.mark.expect_log("{pattern}")
def test_one():
    pass
""",
    )

    assert result.ret != 0
    result.stdout.fnmatch_lines(["*would allow any message*"])


def test_messages_from_shutting_down_count(pytester: pytest.Pytester) -> None:
    """A warning logged while a test's fixtures are torn down is seen."""
    result = _run(
        pytester,
        """
@pytest.fixture
def server(fail_on_unexpected_log):
    yield
    logging.getLogger("custom_components.iotawatt").warning("while closing")

def test_one(server):
    pass
""",
    )

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*custom_components.iotawatt: while closing*"])


_LEFTOVER = "Task <Task cancelled name='Task-7' coro=<{}() done>> was still running after final writes shutdown stage"


@pytest.mark.parametrize(
    ("task", "errors"),
    [
        ("_async_process_integration_platforms_for_component", 0),
        ("IotawattUpdater.async_refresh", 1),
    ],
)
def test_task_left_running_at_shutdown(
    pytester: pytest.Pytester, task: str, errors: int
) -> None:
    """Only Home Assistant's own platform loading may be left running."""
    result = _run(
        pytester,
        f"""
def test_one():
    logging.getLogger("homeassistant.core").warning({_LEFTOVER.format(task)!r})
""",
    )

    result.assert_outcomes(passed=1, errors=errors)
