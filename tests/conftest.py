"""Shared fixtures for the IoTaWatt fork tests."""

import pytest

from .log_check import fail_on_unexpected_log  # noqa: F401


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    fail_on_unexpected_log,  # noqa: F811
    enable_custom_integrations,
):
    """Allow the custom integration to load in tests.

    The log check is asked for first, so it is set up before Home Assistant and
    torn down after it, and also sees messages logged while shutting down.
    """
    return


@pytest.fixture
async def fake_iotawatt(socket_enabled):
    """A fake IoTaWatt listening on a local port (see tests/fake_iotawatt)."""
    from .fake_iotawatt import FakeIotawatt

    device = FakeIotawatt()
    await device.start()
    yield device
    await device.stop()


@pytest.fixture
async def fake_recorded_iotawatt(socket_enabled):
    """A fake IoTaWatt that answers like a real recorded device."""
    from .fake_iotawatt import FakeIotawatt

    device = FakeIotawatt.from_recording()
    await device.start()
    yield device
    await device.stop()
