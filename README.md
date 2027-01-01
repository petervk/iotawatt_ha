# IoTaWatt for Home Assistant

[![Quality scale: Platinum](https://img.shields.io/badge/quality%20scale-platinum%20(self--assessed)-e5e4e2)](custom_components/iotawatt/quality_scale.yaml)
[![Release](https://img.shields.io/github/v/release/petervk/iotawatt_ha)](https://github.com/petervk/iotawatt_ha/releases)
[![HACS: custom repository](https://img.shields.io/badge/HACS-custom%20repository-orange)](#installing)
[![License: Apache-2.0](https://img.shields.io/github/license/petervk/iotawatt_ha)](LICENSE)

A dependable, actively maintained [IoTaWatt](https://iotawatt.com) integration for Home Assistant. It is the built-in integration plus unique IDs for **every** sensor (including outputs), protection against the bad data an unstable IoTaWatt produces, gentler polling, device health sensors and a diagnostics download. It follows each Home Assistant release and moves your existing setup over with its history.

It is a community project, not part of Home Assistant, built on the built-in integration and the same library (`ha-iotawattpy`). It meets the Platinum rules of Home Assistant's integration quality scale (self-assessed; see [quality_scale.yaml](custom_components/iotawatt/quality_scale.yaml)).

## Why use this instead of the built-in integration

- **Every sensor is manageable.** The built-in integration gives unique IDs only to inputs, so outputs can't be renamed, given an area or managed in the UI. Here, inputs and outputs all have unique IDs and sit on the IoTaWatt device. See [Unique IDs for outputs](#unique-ids-for-outputs).
- **It copes with an unstable IoTaWatt.** Impossible readings (such as -1e17 W) are ignored, sensors that briefly vanish come back with their history (Home Assistant 2027.1 does this itself), a changed unit is picked up without a restart, a dropped request is retried once, and waits grow while the device keeps failing. Each fix, with its limits and how it is tested, is in [docs/fixes.md](docs/fixes.md).
- **It is gentle on the device.** Polling stays at 30 seconds, channel lists are read every 10 minutes, requests are spaced out and garbled answers are refused. The IoTaWatt is a small chip that crashes under load ([why](docs/stability.md)).
- **You can see how the device is doing.** Connection, restarts, Wi-Fi, free memory, data log delay and clock battery sensors, an optional Restart button, and a diagnostics download for bug reports.
- **Setup is easy to keep working.** The IoTaWatt is found automatically, a changed address is usually picked up, **Reconfigure** changes the address or login without losing history, and a changed password is asked for instead of leaving sensors unavailable. A different IoTaWatt at the stored address is refused, so its readings are not mixed into yours (checked when the integration connects).
- **Switching keeps your history.** Installs from `kuralabs/iotawatt_ha`, `darek-margas/iotawatt_ha`, `llamafilm/iotawatt-hacs` and `No-Signal/ha-iotawatt` are migrated automatically.
- **It is tested.** Automated tests on the oldest and newest supported Home Assistant (100% coverage of the integration, strict type checking), an end-to-end test against a fake IoTaWatt, and a check against the real Home Assistant container before each release.

**What it does not have, on purpose:** lifetime energy sensors, second-by-second power and a polling interval setting. More requests mean more load on the IoTaWatt. [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt) and [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) offer some of these. For fast grid and solar surplus readings, [`horizonteroot/ha-iotawatt-plus`](https://github.com/horizonteroot/ha-iotawatt-plus) is a separate integration that can run beside this one.

## Installing

Requires Home Assistant 2027.1 or newer. Back up first. This integration replaces the built-in IoTaWatt integration (same `iotawatt` domain), and Home Assistant asks you to confirm that.

<!-- ha-marketplace:exclude-start -->
1. As an administrator, go to **Settings → Marketplace** (formerly HACS) and select **Add from link**.
2. Enter `https://github.com/petervk/iotawatt_ha` and select **Add**. If asked for the type, choose *Integration*.
3. Open **IoTaWatt (unique IDs + other fixes)** and select **Install**, then restart Home Assistant when asked.
4. If you are not already using IoTaWatt, add it as described in [Setting up](#setting-up).

**Already using the built-in integration?** You don't need to remove it. Your entry carries over, inputs keep their history, and outputs are added to the IoTaWatt device. If you have a manual copy in `custom_components/iotawatt`, delete that folder first.

**Updating:** new versions appear as an update in Home Assistant. The [release notes](https://github.com/petervk/iotawatt_ha/releases) list the changes and the minimum Home Assistant version.
<!-- ha-marketplace:exclude-end -->

## Setting up

If your IoTaWatt still has its default name (or one starting with `iotawatt`), Home Assistant usually finds it and shows it under **Settings → Devices & services** as discovered; select **Add** and confirm. Otherwise use **Add integration → IoTaWatt**. Setup asks for up to three values:

- **Host**: the host name or IP address of your IoTaWatt, for example `iotawatt.local` or `192.168.1.50`. A pasted `http://` address works too; `https://` and paths are refused. A reserved address on your router stops it changing. Setup checks that the device answers before saving.
- **Username** and **Password**: asked only if the IoTaWatt has a login. Use the ones from the device's own web page. The *user* login is enough for the sensors; the optional Restart button needs *admin*.

There is no options page: polling intervals are fixed on purpose. To change the address or login without losing entities and history, use **Reconfigure** in the entry's three-dot menu; a different IoTaWatt is refused. If the password changes, Home Assistant asks for the new one.

## What you get

Power and energy sensors for every input and output, plus diagnostic sensors and a Restart button on one IoTaWatt device. **Every entity, its unit, default state, update interval and limits are listed in [docs/entities.md](docs/entities.md)**, which also has use cases and troubleshooting.

## Unique IDs for outputs

Inputs keep core's unique ID (`{mac}-input-{channel}-{unit}`). Outputs get `{MAC}_Output_{name}`, the format of the earlier `kuralabs/iotawatt_ha` fork ([core issue #87182](https://github.com/home-assistant/core/issues/87182)).

> [!WARNING]
> **Home Assistant does not accept this change, and it is not expected to.** An IoTaWatt output has no permanent identifier, so its unique ID is built from the output's name, and a name can change ([core PR #86834](https://github.com/home-assistant/core/pull/86834#issuecomment-1470576966), [developer documentation](https://developers.home-assistant.io/docs/entity_registry_index/)). A permanent ID would have to come from the IoTaWatt firmware ([feature request](https://community.iotawatt.com/t/feature-request-unique-identification-of-outputs/5444/3)).

### Known problems

- **Renaming a channel or output on the IoTaWatt creates a new entity.** The old one stops updating, and so do its history, dashboards, automations and Energy dashboard entries until you point them at the new one. Rename entities in Home Assistant instead.
- **Going back to the built-in integration orphans the outputs.** It does not create output sensors, so they become unavailable. Inputs carry over with their history, and the fork's fixes are lost.

## Switching

- **From `kuralabs/iotawatt_ha`:** migrated automatically on first start; the `_wh_last` sensors are no longer created. See [docs/migrating-from-kuralabs.md](docs/migrating-from-kuralabs.md) (including the harmless "Outdated IoTaWatt library" notice).
- **From `darek-margas/iotawatt_ha`, `llamafilm/iotawatt-hacs` or `No-Signal/ha-iotawatt`:** migrated automatically; output sensors keep their entities and history, extras those forks had are not carried over. See [docs/migrating-from-other-forks.md](docs/migrating-from-other-forks.md).
- **From `horizonteroot/ha-iotawatt-plus`:** nothing to migrate; it can stay installed beside this one.

### Going back to the built-in integration

1. Go to **Settings → Marketplace**, open **IoTaWatt (unique IDs + other fixes)** and select **Remove**.
2. Restart Home Assistant. The built-in integration takes over your existing entry.
3. Inputs keep their history. Outputs become unavailable; delete them under **Settings → Devices & services → Entities** once nothing uses them.

## Troubleshooting

- **Sensors often go unavailable?** Check the IoTaWatt's own **Status** page. If its running time keeps resetting to a few minutes, the device is restarting, which this integration cannot prevent. See [About IoTaWatt stability](docs/stability.md).
- **Other problems:** see [docs/entities.md](docs/entities.md#troubleshooting).
- **Reporting a bug:** use the [issue form](https://github.com/petervk/iotawatt_ha/issues/new/choose), not Home Assistant or the IoTaWatt project. Attach the diagnostics file (**Download diagnostics** on the IoTaWatt device page; it has the device's health and recent errors, without the address, username, password or MAC address) and include your versions and any IoTaWatt lines from the Home Assistant log.

## Supporting the project

The integration is free. If it saves you time, you can [sponsor the maintainer on GitHub](https://github.com/sponsors/petervk). It is optional and changes nothing in the integration.

## Credits

Derived from the Home Assistant core IoTaWatt integration by Greg Diehl, Stefan Agner, Jean-Yves Avenard and Charles Garwood. The unique ID change for outputs comes from the [`kuralabs/iotawatt_ha`](https://github.com/kuralabs/iotawatt_ha) fork (commits by Carlos Jenkins; its `LICENSE` names KuraLabs S.R.L. as copyright holder). The password prompt is adapted from [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) and the diagnostics download from [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt), both Apache-2.0. An older version is at [`gtdiehl/iotawatt_ha`](https://github.com/gtdiehl/iotawatt_ha).

The integration talks to the device through the [`ha-iotawattpy`](https://github.com/home-assistant-libs/iotawattpy) library by Greg Diehl and Stefan Agner (as listed on PyPI).

The IoTaWatt device and firmware were created by Bob Lemaire. The integration's icon is the IoTaWatt icon from his repository, used with his permission. "IoTaWatt" is a trademark of IoTaWatt, Inc. This is an unofficial community project and is not affiliated with IoTaWatt or Bob Lemaire; please report problems here, not to them.

Parts of this code were written with Claude (Anthropic), under Peter's direction and review. See `NOTICE` for the full list of derived works.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Modifications copyright (C) 2026 petervk. The original code's copyright remains with its authors (see Credits).
