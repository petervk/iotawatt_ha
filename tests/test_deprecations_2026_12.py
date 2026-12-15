"""Home Assistant 2026.12 deprecations that touch this integration.

Both come from the Home Assistant developer blog (2026-11-13 and 2026-11-19).
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from custom_components.iotawatt.entity import IotawattEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.update_coordinator import UpdateFailed

from .test_backoff import _setup

DEVICE_INFO_WARNING = "which is deprecated as device infos are dataclasses"


def _fields(info: object) -> dict[str, object]:
    """The set fields of a device info (a dict before 2026.12, a dataclass after)."""
    if hasattr(info, "as_dict"):
        return info.as_dict()  # type: ignore[no-any-return]
    return dict(info)  # type: ignore[call-overload]


def test_device_info_is_not_used_like_a_dict(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Setting the firmware version must not log the 2026.12 dict warning.

    Home Assistant 2026.12 warns, and 2027.12 fails, when a DeviceInfo is used
    like a dict (``device_info["sw_version"] = ...``).
    """
    with caplog.at_level(logging.WARNING):
        entity = IotawattEntity(MagicMock(), "AABBCCDDEEFF", sw_version="02_08_03")

    assert DEVICE_INFO_WARNING not in caplog.text
    assert _fields(entity.device_info)["sw_version"] == "02_08_03"


def test_unknown_firmware_version_leaves_the_field_unset() -> None:
    """No firmware version known: do not send None, which would clear it."""
    entity = IotawattEntity(MagicMock(), "AABBCCDDEEFF")

    assert "sw_version" not in _fields(entity.device_info)


@pytest.mark.skipif(
    not hasattr(update_coordinator, "UpdateFailedUnreachable"),
    reason="needs Home Assistant 2026.12 (older versions log an error as before)",
)
async def test_unreachable_device_is_logged_at_info_not_error(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A device that is off or unplugged is not an error in the log.

    Home Assistant's log-when-unavailable rule: say once, at info level, that
    the device went away. ``UpdateFailedUnreachable`` (2026.12) does that.
    """
    entry, device = await _setup(hass)
    device.down = True

    with (
        patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0),
        caplog.at_level(logging.INFO),
    ):
        await entry.runtime_data.async_refresh()

    assert isinstance(entry.runtime_data.last_exception, UpdateFailed)
    assert not entry.runtime_data.last_update_success
    update_logs = [
        r for r in caplog.records if r.name == "custom_components.iotawatt.coordinator"
    ]
    assert [r.levelno for r in update_logs if "unavailable" in r.getMessage()] == [
        logging.INFO
    ]
    assert not [r for r in update_logs if r.levelno >= logging.ERROR]
