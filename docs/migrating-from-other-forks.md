# Coming from another IoTaWatt fork

Supported starting points: [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha), [`llamafilm/iotawatt-hacs`](https://github.com/llamafilm/iotawatt-hacs) and [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt). (For `kuralabs/iotawatt_ha`, see [migrating-from-kuralabs.md](migrating-from-kuralabs.md).)

## What happens

These forks use the same input IDs as this integration, but each gives **output** sensors its own unique ID. On the first start, this integration rewrites those output IDs to its own format, so output sensors keep their entity ID, name, area, icon and history instead of coming back as new entities.

| Coming from | Output ID before | After |
| --- | --- | --- |
| darek-margas | `{MAC}-output-{name}` | `{MAC}_Output_{name}` |
| llamafilm, No-Signal | `{MAC}-output-{name}-{unit}` | `{MAC}_Output_{name}` |

The migration changes unique IDs only, never entity IDs; never deletes anything; skips and logs a warning if the new ID is already used by another entity; and is safe to run on every start.

## What does not carry over

Sensors this integration does not have are left alone and show as unavailable until you remove them in **Settings → Entities**. Check that nothing uses them first:

- **darek-margas:** the optional lifetime energy sensors (and the VARh running total option).
- **llamafilm:** the per-interval `_wh_last` energy sensors (core dropped them because they broke long-term statistics).
- **No-Signal:** the lifetime and live power sensors, and the device status sensors (uptime, WiFi, uploaders and so on). The polling interval option is ignored; this integration polls every 30 seconds as core does.

## How to switch

1. Back up Home Assistant.
2. In **Settings → Marketplace** (formerly HACS), remove the other IoTaWatt repository. Don't remove the IoTaWatt integration entry itself: keeping it is what keeps your entities.
3. Install this integration (see [Installing](../README.md#installing)) and restart Home Assistant.

Rolling back means restoring the backup, because the other fork does not recognise the rewritten output IDs.
