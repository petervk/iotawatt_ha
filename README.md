# IoTaWatt for Home Assistant

A dependable, actively maintained IoTaWatt integration for Home Assistant. It is the built-in integration plus: unique IDs and a device for **every** sensor (including outputs), protection against the bad data and dropped requests an unstable IoTaWatt produces, gentler polling, a password prompt, device health sensors, and diagnostics for problem reports. It keeps up with each Home Assistant release and moves your existing setup over with its history.

It is a community project, not part of Home Assistant, and is based on the built-in integration and the same library (`ha-iotawattpy`). Credit to the original authors is in [Credits](#credits).

![Platinum](https://img.shields.io/badge/quality%20scale-platinum-e5e4e2) Meets the Platinum rules (which include all the Bronze, Silver and Gold rules) of Home Assistant's integration quality scale (self-assessed; see [quality_scale.yaml](custom_components/iotawatt/quality_scale.yaml)).

## Why use this instead of the built-in integration or another fork

- **Every sensor is manageable.** The built-in integration gives unique IDs only to inputs, so outputs can't be renamed, given an area or managed in the UI. Here, inputs and outputs all have unique IDs and sit on the IoTaWatt device.
- **It copes with an unstable IoTaWatt.** Impossible readings (such as -1e17 W) are ignored, sensors that briefly vanish are kept, a dropped request is retried once, and waits grow while the device keeps failing. Each fix is described, with its limits, in [docs/fixes.md](docs/fixes.md).
- **It is gentle on the IoTaWatt.** Polling stays at 30 seconds, the channel lists are read every 10 minutes instead of every 30 seconds, requests are spaced out and garbled answers are refused. The device is a small chip that crashes under load. See [About IoTaWatt stability](#about-iotawatt-stability).
- **You can see how the device is doing.** Sensors on the device page show whether it is connected, when it last restarted, Wi-Fi signal and network, free memory, how far behind its data log is and the clock battery. More (data log size, sampling rate, uploader status and others) are available and switched off until you enable them. It is read every 5 minutes with one small request. An optional *Restart* button is off by default.
- **Problems are easy to report.** A diagnostics download on the device page gives a file for bug reports, with the address, username, password and MAC address removed.
- **A changed password is handled.** Home Assistant asks for the new one instead of the sensors staying unavailable until you remove and re-add the integration.
- **It keeps up with Home Assistant.** Changes to the built-in integration are brought over (currently matching Home Assistant 2026.12). A weekly automated check flags new core changes, and the fork is tested against each Home Assistant beta before the final release.
- **It is tested.** Every change runs an automated test suite on both the oldest and newest supported Home Assistant, including a check that energy statistics survive a restart. A fake IoTaWatt that answers like a real device lets the tests run end to end, and before each release the real Home Assistant container is started against it.
- **Switching keeps your history.** Installs from `kuralabs/iotawatt_ha`, `darek-margas/iotawatt_ha`, `llamafilm/iotawatt-hacs` and `No-Signal/ha-iotawatt` are migrated automatically, so output sensors keep their entities and history. Each of those uses a different output ID, so without migration every output would come back as a new entity.

**What it does not have.** It does not offer lifetime energy sensors, second-by-second power or a configurable polling interval, on purpose: more requests mean more load on the IoTaWatt. [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt) and [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) offer some of these. For fast grid and solar surplus readings in automations, [`horizonteroot/ha-iotawatt-plus`](https://github.com/horizonteroot/ha-iotawatt-plus) is a separate integration that can run beside this one.

## Unique IDs for outputs

The built-in integration gives unique IDs only to inputs. Without a unique ID, an output cannot be renamed, assigned to an area or managed in the UI ([core issue #87182](https://github.com/home-assistant/core/issues/87182)). This integration gives outputs a unique ID and attaches all sensors to the IoTaWatt device.

- **Inputs** use the same unique ID as the built-in integration: `{mac}-input-{channel}-{unit}`.
- **Outputs** use `{MAC}_Output_{name}`, the format of the earlier `kuralabs/iotawatt_ha` fork.

> [!WARNING]
> **Home Assistant does not accept this change, and it is not expected to.** An IoTaWatt output has no permanent identifier, so its unique ID is built from the output's name. Home Assistant requires unique IDs that never change, and a name can change ([core PR #86834](https://github.com/home-assistant/core/pull/86834#issuecomment-1470576966), [developer documentation](https://developers.home-assistant.io/docs/entity_registry_index/)). A permanent output ID would have to come from the IoTaWatt firmware ([IoTaWatt feature request](https://community.iotawatt.com/t/feature-request-unique-identification-of-outputs/5444/3)). Read "Known problems" below before installing.

### Known problems

- **Renaming a channel or output on the IoTaWatt creates a new entity.** The old entity stops updating, and so do its history, dashboards, automations, helpers and Energy dashboard entries until you point them at the new one. Rename entities in Home Assistant instead, and avoid renaming channels and outputs on the device.
- **Going back to the built-in integration orphans the outputs.** It does not create output sensors, so they become unavailable. Inputs carry over with their history. The fixes below are also lost.

## Fixes over the built-in integration

These fixes are not tied to the output IDs. Details, limits and tests are in [docs/fixes.md](docs/fixes.md).

- **Statistics no longer jump after a restart.** Before Home Assistant 2026.12, the built-in integration could add an energy sensor's whole reading to its statistics after a restart. Home Assistant 2026.12 fixed this itself; the fork has the same fix, so it also applies on 2026.11.
- **Impossible readings are ignored.** An unstable IoTaWatt can send values such as -1e17 W. Readings far beyond any real value, and energy readings with an impossible reset time, make the sensor show *unknown* for that update instead of a garbage number.
- **Sensors that briefly disappear are kept.** If the IoTaWatt leaves a sensor out of one answer, the sensor shows *unavailable* instead of being deleted. It is removed only if it stays missing for about 5 minutes.
- **One retry before sensors go unavailable.** If an update from the IoTaWatt fails, it is tried once more after 2 seconds, so one dropped request no longer makes every sensor unavailable for 30 seconds.
- **Longer waits while the device keeps failing.** After 3 failed updates in a row the wait before the next one doubles, up to 2 minutes, and goes back to 30 seconds after the first update that works.
- **Gentler polling.** The IoTaWatt's channel lists are read every 10 minutes instead of every 30 seconds, requests are spaced out, and a garbled answer (a row with the wrong number of values) is refused instead of putting values on the wrong sensors. A stopgap: suggested to the library, and to be dropped if the library does it.
- **Asks for the new password.** If the IoTaWatt's password is changed, Home Assistant shows a notice to re-enter it, instead of the sensors staying unavailable until the integration is removed and added again. Adapted from [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) (Apache-2.0).
- **No duplicate entries.** Adding an IoTaWatt that is already set up (even by another name or address) is refused. It is recognised by its MAC address.

## Other additions

- **Diagnostics download.** On the IoTaWatt device page, **Download diagnostics** saves a file you can attach to a problem report. The address, username and password are removed, and the MAC address is not included. Adapted from [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt) (Apache-2.0).
- **Device diagnostic sensors.** On the IoTaWatt device page: a connection on/off sensor, when it last restarted, Wi-Fi signal, when its Wi-Fi link last came up, Wi-Fi network name and IP address, free memory, how far behind its data log is, and a clock battery warning (line frequency and the rest of what the device's status page offers are there too, switched off until you enable them: data log size, sampling rate, and uploader status and last post for Emoncms, Influx and PVOutput; details such as the Wi-Fi channel and last uploader error are attributes, and settings that never change, such as time zone and whether passwords are set, are in the diagnostics download). Read every 5 minutes with one small request. There is also a *Restart* button for the device, switched off until you enable it (it needs the admin login). Use a dashboard button card with confirmation turned on if you enable it. Details in [docs/fixes.md](docs/fixes.md).

**Every entity, its unit, whether it is on by default, how often it updates and what it cannot do are listed in [docs/entities.md](docs/entities.md).**

## Installing

Requires Home Assistant 2026.11 or newer. This integration replaces the built-in IoTaWatt integration (it uses the same `iotawatt` domain), and Home Assistant asks you to confirm that when you install it.

<!-- ha-marketplace:exclude-start -->
1. As an administrator, go to **Settings → Marketplace** (formerly HACS) and select **Add from link**.
2. Enter `https://github.com/petervk/iotawatt_ha` and select **Add**. If asked for the type, choose *Integration*.
3. Open **IoTaWatt (unique IDs + other fixes)** and select **Install**. This integration replaces the built-in IoTaWatt integration (it uses the same `iotawatt` domain), and Home Assistant asks you to confirm that.
4. Restart Home Assistant when asked.
5. If you are not already using IoTaWatt, add it under **Settings → Devices & services → Add integration**.

Back up Home Assistant before installing or updating.

**Already using the built-in integration?** You don't need to remove it. Your existing IoTaWatt entry carries over, and inputs keep their history. Outputs are added to the IoTaWatt device. If you have a manual copy in `custom_components/iotawatt`, delete that folder first.

**Updating:** new versions appear as an update in Home Assistant. Each release's notes on the [Releases page](https://github.com/petervk/iotawatt_ha/releases) list the changes and the minimum Home Assistant version.
<!-- ha-marketplace:exclude-end -->

## Setting up

If your IoTaWatt still has its default name (or one starting with `iotawatt`), Home Assistant usually finds it by itself and shows it under **Settings → Devices & services** as discovered; select **Add** and confirm. If you set it up already, a changed address is picked up automatically. Otherwise add the integration under **Settings → Devices & services → Add integration → IoTaWatt**. Setup asks for up to three values:

- **Host**: the host name or IP address of your IoTaWatt on the local network, for example `iotawatt.local` or `192.168.1.50` (no `http://`). Your router's list of connected devices shows the address; a fixed (reserved) address stops it changing later. Setup checks that the device answers before it saves anything.
- **Username** and **Password**: asked only if the IoTaWatt has a login. Use the user name and password you set on the device's own web page. The *user* login is enough for the power and energy sensors; the optional Restart button needs the *admin* login. If the device has no login, Home Assistant does not ask for these two.

Nothing else can be set. There is no options page, because the polling intervals are fixed on purpose (see [docs/entities.md](docs/entities.md#data-updates)). If the password changes later, Home Assistant asks for the new one. To change the address (or the login) without losing your entities and history, open the entry under **Settings → Devices & services → IoTaWatt**, select the three-dot menu and **Reconfigure**. Home Assistant checks that the same device answers at the new address and refuses a different IoTaWatt.


## Going back to the built-in integration

1. Go to **Settings → Marketplace**, open **IoTaWatt (unique IDs + other fixes)** and select **Remove**.
2. Restart Home Assistant. The built-in IoTaWatt integration takes over your existing entry.
3. Inputs keep their history. Outputs become unavailable; delete them under **Settings → Devices & services → Entities** once nothing uses them.

## Coming from `kuralabs/iotawatt_ha`

Installs that started from the `kuralabs/iotawatt_ha` 1.0.0 fork are migrated automatically on first start. Two things change: the per-period `_wh_last` sensors are no longer created, and input unique IDs are rewritten to the built-in format. Back up first. See [docs/migrating-from-kuralabs.md](docs/migrating-from-kuralabs.md) for the details.

### Outdated library (installs that started from `kuralabs/iotawatt_ha`)

If Home Assistant shows the repair notice "Outdated IoTaWatt library", see [Outdated library](docs/migrating-from-kuralabs.md#outdated-library) in the migration guide. It is harmless, and nothing needs to be done urgently.

## Coming from another fork

Installs from `darek-margas/iotawatt_ha`, `llamafilm/iotawatt-hacs` or `No-Signal/ha-iotawatt` are migrated automatically on first start: output sensors keep their entities and history. Extras those forks had (lifetime, live or status sensors) are not carried over. Back up first. See [docs/migrating-from-other-forks.md](docs/migrating-from-other-forks.md).

`horizonteroot/ha-iotawatt-plus` is a separate integration, not a fork, so there is nothing to migrate: it can stay installed beside this one.

## About IoTaWatt stability

The IoTaWatt runs on a small chip (an ESP8266) with little free memory, and it answers one request at a time. Some units crash and restart often: one unit studied while building these fixes restarted about once an hour, and about a third of its crashes happened while it was answering Home Assistant's regular update. Around a crash it can drop requests or send impossible numbers.

This integration keeps that bad data out of Home Assistant, but it cannot stop the device from crashing. That is also why it does not poll faster or read extra pages from the device: every request uses the IoTaWatt's memory.

If your sensors often go unavailable, check the IoTaWatt's own **Status** page. If its running time keeps going back to a few minutes, the device is restarting, and the cause is on the IoTaWatt side rather than in Home Assistant.

## Reporting a problem

Please report problems with this integration [here, using the issue form](https://github.com/petervk/iotawatt_ha/issues/new/choose), not to Home Assistant or the IoTaWatt project. Include your versions, any IoTaWatt lines from the Home Assistant log and, if you can, the diagnostics file (see above).

## Supporting the project

The integration is free. If it saves you time, you can [sponsor the maintainer on GitHub](https://github.com/sponsors/petervk). It is optional and changes nothing in the integration.

## Credits

This integration is derived from the Home Assistant core IoTaWatt integration by Greg Diehl, Stefan Agner, Jean-Yves Avenard and Charles Garwood. The unique ID change for outputs comes from the [`kuralabs/iotawatt_ha`](https://github.com/kuralabs/iotawatt_ha) fork (commits by Carlos Jenkins; its `LICENSE` names KuraLabs S.R.L. as copyright holder). The password prompt is adapted from [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) and the diagnostics download from [`No-Signal/ha-iotawatt`](https://github.com/No-Signal/ha-iotawatt), both Apache-2.0. An older version is at [`gtdiehl/iotawatt_ha`](https://github.com/gtdiehl/iotawatt_ha).

The integration talks to the device through the [`ha-iotawattpy`](https://github.com/home-assistant-libs/iotawattpy) library by Greg Diehl and Stefan Agner (as listed on PyPI). Thanks to them and to everyone who maintains it.

The IoTaWatt device and its firmware were created by Bob Lemaire, and the integration's icon is the IoTaWatt icon from his repository. "IoTaWatt" is a trademark of IoTaWatt, Inc. This is an unofficial community project and is not affiliated with IoTaWatt or Bob Lemaire. Please report problems here, not to them.

Parts of this code were written with Claude (Anthropic), under Peter's direction and review. See `NOTICE` for the full list of derived works.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Modifications copyright (C) 2026 petervk. The original code's copyright remains with its authors (see Credits).
