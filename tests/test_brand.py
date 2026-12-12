"""Tests for the brand images the Marketplace and HACS look for."""

from pathlib import Path
import struct

ICON = (
    Path(__file__).parent.parent
    / "custom_components"
    / "iotawatt"
    / "brand"
    / "icon.png"
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def test_icon_is_a_square_png() -> None:
    """The integration ships its own icon, a square PNG of at least 256 px."""
    assert ICON.is_file(), "custom_components/iotawatt/brand/icon.png is missing"
    data = ICON.read_bytes()
    assert data.startswith(PNG_SIGNATURE)
    width, height = struct.unpack(">II", data[16:24])
    assert width == height
    assert width >= 256
