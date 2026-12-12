"""Tests for ``PARALLEL_UPDATES`` on each platform (issue #68).

Home Assistant's quality-scale rule asks every platform to say how many
entity updates may run at once. Sensors and binary sensors read from the
coordinator, so they need no limit (0). The restart button sends a command
to the device, so only one may run at a time (1).
"""

import pytest

from custom_components.iotawatt import binary_sensor, button, sensor


@pytest.mark.parametrize(
    ("platform", "expected"),
    [(sensor, 0), (binary_sensor, 0), (button, 1)],
    ids=["sensor", "binary_sensor", "button"],
)
def test_parallel_updates(platform, expected: int) -> None:
    """Each platform sets PARALLEL_UPDATES to the documented value."""
    assert getattr(platform, "PARALLEL_UPDATES", None) == expected
