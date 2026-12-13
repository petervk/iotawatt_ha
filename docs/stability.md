# About IoTaWatt stability

The IoTaWatt runs on a small chip (an ESP8266) with little free memory, and it answers one request at a time. Some units crash and restart often: one unit studied while building these fixes restarted about once an hour, and about a third of its crashes happened while it was answering Home Assistant's regular update. Around a crash it can drop requests or send impossible numbers.

This integration keeps that bad data out of Home Assistant, but it cannot stop the device from crashing. That is also why it does not poll faster or read extra pages from the device: every request uses the IoTaWatt's memory.

If your sensors often go unavailable, check the IoTaWatt's own **Status** page. If its running time keeps going back to a few minutes, the device is restarting, and the cause is on the IoTaWatt side rather than in Home Assistant.

Back to the [README](../README.md#troubleshooting).
