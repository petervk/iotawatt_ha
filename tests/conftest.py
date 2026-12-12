"""Shared fixtures for the IoTaWatt fork tests."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow the custom integration to load in tests."""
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
