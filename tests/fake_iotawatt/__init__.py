"""A fake IoTaWatt: serves the device's HTTP API so the real code can talk to it."""

from .device import FakeIotawatt, Fault

__all__ = ["FakeIotawatt", "Fault"]
