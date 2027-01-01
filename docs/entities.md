# What this integration provides

This page lists every entity the integration creates, what it shows, and what is on or off by default. It follows the headings Home Assistant asks of integration documentation (see [Documentation standard](#documentation-standard)), so nothing needs to be found out by installing it.

Everything belongs to one device, **IoTaWatt**, which Home Assistant identifies by the device's MAC address. The device page shows the firmware version once the status read (below) has worked, and updates it when the IoTaWatt updates its firmware. Its **Visit** link opens the IoTaWatt's own web page at the address set in the integration.

- [Supported devices](#supported-devices)
- [Setting up](#setting-up)
- [Data updates](#data-updates)
- [Power and energy sensors (inputs and outputs)](#power-and-energy-sensors-inputs-and-outputs)
- [Device diagnostic sensors](#device-diagnostic-sensors)
- [Restart button](#restart-button)
- [Unique IDs](#unique-ids)
- [When an entity is unavailable or unknown](#when-an-entity-is-unavailable-or-unknown)
- [Leftover sensors](#leftover-sensors)
- [Use cases and examples](#use-cases-and-examples)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [Removing the integration](#removing-the-integration)
- [Documentation standard](#documentation-standard)

## Supported devices

- **Supported:** the [IoTaWatt](https://iotawatt.com) open-source electricity monitor (ESP8266), reached over your local network by host name or IP address. The device's own login (admin or user) is used if one is set.
- **Tested firmware:** 02_08_03 and 02_08_04. Other versions should work for the power sensors. The diagnostic sensors read the device's `/status` page, which differs a little between firmware versions; a value that is missing shows as *unknown*.
- **Not supported:** other energy monitors, and the IoTaWatt's cloud services.
- **Library:** `ha-iotawattpy`, the same as the built-in integration.

## Setting up

Add the integration under **Settings → Devices & services → Add integration → IoTaWatt**. Setup asks for up to three values:

- **Host**: the host name or IP address of your IoTaWatt on the local network, for example `iotawatt.local` or `192.168.1.50`. A pasted `http://` address works too; `https://` and paths are refused. Your router's list of connected devices shows the address; a fixed (reserved) address stops it changing later. Setup checks that the device answers before it saves anything.
- **Username** and **Password**: asked only if the IoTaWatt has a login. Use the user name and password you set on the device's own web page. The *user* login is enough for the power and energy sensors; the optional Restart button needs the *admin* login. If the device has no login, Home Assistant does not ask for these two.

To change the host or login later, use **Reconfigure** in the entry's three-dot menu. Nothing else can be set. There is no options page, because the polling intervals are fixed on purpose (see [Data updates](#data-updates)). If the password changes later, Home Assistant asks for the new one.

## Data updates

The integration **polls** the device over the local network. Nothing is pushed.

| What | How often | Request |
| --- | --- | --- |
| Power and energy sensors | every 30 seconds | the library's usual queries. Its lists of inputs and outputs are read every 10 minutes, not every 30 seconds. |
| Diagnostic sensors | every 5 minutes, and once after the power poll recovers from a failure (at least 2 minutes after the previous read) | one `/status` request (a few hundred bytes to about 1 KB) |

- A failed power poll is retried once after 2 seconds. After 3 failed polls in a row the wait doubles, up to 2 minutes, and returns to 30 seconds after the first success.
- The diagnostic read is skipped while the power poll is failing, and is never retried, so a struggling device is not asked for more.
- Neither interval can be changed. This is on purpose: the IoTaWatt is a small chip that can crash under load. The 5 minute interval is a guess; 30 seconds matches the device's own data logging.
- There is no API limit, since nothing leaves your network.

Why it is built this way, and how each part is tested, is in [fixes.md](fixes.md).

## Power and energy sensors (inputs and outputs)

One sensor is created for every **input** (channel) and **output** set up on the IoTaWatt, and new ones appear without a restart. The sensor name is the name set on the IoTaWatt, shown after the device name like every Home Assistant entity (for example "IoTaWatt solar"). The sensors set Home Assistant's `has_entity_name` (the device name goes in front, the entity name follows), so renaming the device in Home Assistant renames the start of every sensor name; names you gave a sensor yourself are kept, and existing entity IDs do not change. These names are not translated, because they are the names you typed on the IoTaWatt; every other entity name (diagnostic sensors, the Restart button) is translated. The unit (and so the kind of sensor) comes from the IoTaWatt as well: each input or output gives one sensor in that unit, and if the unit is Watts it also gives an energy (Wh) sensor. A unit changed on the IoTaWatt is picked up without a restart, within about 10 minutes (see [docs/fixes.md](fixes.md#a-changed-unit-is-picked-up-without-a-restart)).

There is only ever one device, so there are no stale devices to clean up. When you delete a channel or output on the IoTaWatt, its enabled sensors are removed if Home Assistant is running (after the short wait described under *When an entity is unavailable or unknown*) and the device stays. Some sensors can be left behind: see [Leftover sensors](#leftover-sensors).

Attributes on every one: `type` (`Input` or `Output`), and for inputs also `channel` (the channel number).

| IoTaWatt unit | Unit in Home Assistant | Device class | State class | On by default |
| --- | --- | --- | --- | --- |
| Watts | W | power | measurement | **yes** |
| WattHours | Wh | energy | total (with `last_reset`) | **yes** |
| Volts | V | voltage | measurement | no |
| Amps | A | current | measurement | no |
| Hz | Hz | frequency | measurement | no |
| PF (power factor) | % (the device's 0 to 1 value times 100) | power factor | measurement | no |
| VA | VA | apparent power | measurement | no |
| VAR | var | reactive power | measurement | no |
| VARh | VARh | none | measurement | no |
| any other unit | none | none | none | yes |

Notes:

- Energy sensors (WattHours) **count from the start of the day** on the IoTaWatt (it integrates daily) and reset at its midnight. `last_reset` carries that time, so Home Assistant's statistics and the Energy dashboard handle the reset. They are not lifetime totals.
- VARh sensors show the reactive energy **since the previous reading** (about 30 seconds), not a running total. So they have no device class, which in Home Assistant is for running totals.
- Power can be negative where it is real, for example solar feed-in or export.
- Impossible values (for example -1e17 W, which an unstable IoTaWatt can send) are ignored: the sensor shows *unknown* for that update. The limits are guesses and are listed in [fixes.md](fixes.md#rejecting-impossible-readings).
- Disabled sensors are created but off. Turn them on under **Settings → Devices & services → Entities**.
- Entity category: none (they are the main entities of the device).

**Using them in the Energy dashboard:** create outputs on the IoTaWatt for grid consumption, export and solar (with the formulas for your wiring), then pick those energy (Wh) sensors in the dashboard. The built-in integration's page describes the formulas.

## Device diagnostic sensors

These show how the IoTaWatt itself is doing. All have the entity category **diagnostic**, so they sit under *Diagnostic* on the device page and are left out of dashboards that show only primary entities.

### Sensors on by default

| Entity | Shows | Unit / class |
| --- | --- | --- |
| Last restart | when the device last started | timestamp |
| Wi-Fi signal | signal strength (RSSI) | dBm, signal strength, measurement |
| Wi-Fi connected since | when the current Wi-Fi link came up. A change of this and the network name shows a move between access points | timestamp |
| Wi-Fi network | name (SSID) of the network. Attribute: `channel`, the Wi-Fi channel number | text |
| IP address | the device's address | text |
| Free memory | the device's free working memory (the `stack` value of its status page). A falling trend before a restart points to a memory problem | bytes, data size, measurement |
| Datalog delay | how far the one-minute History data log is behind the device clock | seconds, duration, measurement |
| Connection (binary sensor) | **on** if the last power poll reached the device, **off** if not. It never becomes unavailable, so the history records every outage | connectivity |
| Clock battery low (binary sensor) | **on** if the device reports its clock battery as low | battery |

### Sensors off by default

| Entity | Shows | Unit / class |
| --- | --- | --- |
| Line frequency | mains frequency measured by the device | Hz, 2 decimals |
| History datalog size | size of the one-minute data log. Attributes: `oldest_record` (time of the oldest record), `current_log_size` (the 5-second log, bytes) and `other_logs` (size in bytes of each integration log, such as an Influx one, the device has) | bytes, shown in MB |
| Cycle rate | the device's own sampling statistic (`cyclerate`). Attribute: `channel_rate` (`chanrate`) | none (number) |
| *name* uploader status | one per uploader that is set up on the device (Emoncms, Influx, PVOutput): *running* or *stopped*. Attribute: `message`, the last error text (cut to 255 characters), only when there is one | enum |
| *name* uploader last post | time of the last successful post | timestamp |

Uploader sensors exist only when the device has them, and are added when they first show up in an answer (no restart needed).

**Where the rest went.** The release after 2.9.x removed entities that overlapped or described settings that never change: *Uptime* (use *Last restart*), *Current datalog delay* (use *Datalog delay*), *Current datalog size*, *History datalog start* and the per-integration *datalog size* (now attributes of *History datalog size*), *Wi-Fi channel*, *Channel rate*, the uploader *message*, and *Update channel*, *Time zone offset*, *Daylight saving allowed*, *Admin password set*, *User password set* and *Local access without password*. The last six are in the **Download diagnostics** file under `device_settings`. The passwords themselves are never read. The old entries are deleted from the entity registry on the first start of that release; automations or dashboards that used them need changing.

**What cannot be shown.** The IoTaWatt does not report the *reason* for a restart, a restart count, the lowest free memory since boot, or which access point it joined, so there are no sensors for them. The only record of a restart reason is the device's message log, which this integration never reads, because a large read can crash the device.

## Restart button

- **Restart** (button, device class restart, entity category *configuration*): restarts the IoTaWatt (it sends the device's own `/command?restart`).
- **Off by default.** Enable it under **Settings → Devices & services → Entities**.
- It needs the **admin** login. Without it, Home Assistant shows an error saying the device refused.
- The device answers first and restarts about half a second later; the sensors are unavailable for a short time.
- It is the only action offered. The other `/command` actions (disconnect, delete log, sample, calibration) are left out on purpose, because they delete data or are calibration tools.
- A press is easy to hit by accident. If you put it on a dashboard, use a button card with confirmation turned on.

The integration offers **no other actions (services), triggers or conditions**.

## Unique IDs

| Entity | Unique ID | Notes |
| --- | --- | --- |
| Input sensors | `{mac}-input-{channel}-{unit}` | identical to the built-in integration |
| Output sensors | `{MAC}_Output_{name}` | the fork's change; built from the output's name |
| Diagnostic sensors | `{mac}-status-{key}` | per-uploader ones include the uploader name |
| Connection | `{mac}-status-connectivity` | |
| Restart button | `{mac}-command-restart` | |

Because an output has no permanent ID on the device, **renaming an output on the IoTaWatt creates a new entity** and the old one stops updating. Rename entities in Home Assistant instead. See the [README](../README.md#unique-ids-for-outputs).

## When an entity is unavailable or unknown

- **Power and energy sensors** become *unavailable* when a power poll fails (after its one retry). An enabled sensor the device leaves out of an answer is removed at that update, which is also what happens after you really delete or rename it on the IoTaWatt. If it was only a damaged answer, the sensor comes back by itself once two updates in a row list it again (about a minute), with the same entity ID, name and history.
- **Unknown** means the device sent something impossible (see above), or did not report that value.
- **Diagnostic sensors** become *unavailable* when the status read fails. The power sensors are not affected. The **Connection** sensor shows *off* instead.
- A wrong login makes Home Assistant ask for the new password (a repair notice with a form) instead of leaving every entity unavailable.
- Diagnostic sensors are only created if the library gives access to the device's connection and the first status answer arrives. Otherwise they appear after a later read.

## Leftover sensors

The integration keeps some old entries on purpose, because deleting an entity also loses its name, area and settings. This happens in four cases:

| Case | What you see | How to delete |
| --- | --- | --- |
| A channel or output was deleted or renamed while Home Assistant was off, or while the integration was not loaded | its sensors stay *unavailable* | delete them |
| The deleted or renamed channel or output had sensors that are off (Volts, Amps, VA, PF and so on) | the disabled entries stay, even if Home Assistant was running | enable them first, then delete them |
| An uploader was removed on the IoTaWatt | its two sensors show *unknown* | reload the integration (**Settings → Devices & services → IoTaWatt**, three-dot menu → **Reload**), then delete them |
| An input's unit was changed, or an input or output is no longer in Watts | the input's old sensor, or the energy sensor, stays *unavailable* | delete them |

To delete one, go to **Settings → Devices & services → Entities**, select the entity, open its settings (the cog) and choose **Delete**. Home Assistant only offers **Delete** once the integration no longer provides the entity, which is why the disabled and uploader cases need the extra step.

## Use cases and examples

- Show solar production, grid import and export in the **Energy dashboard** (outputs, Wh).
- Track the circuits of your home, one input per CT clamp, in power graphs.
- Get a message when the device drops off the network or restarts.

```yaml
automation:
  - alias: "IoTaWatt unreachable"
    triggers:
      - trigger: state
        entity_id: binary_sensor.iotawatt_connection   # check your own entity ID
        to: "off"
        for: "00:05:00"
    actions:
      - action: notify.notify
        data:
          message: "The IoTaWatt has not answered for 5 minutes."
```

The same idea works for **Free memory** (a steady fall before restarts), **Wi-Fi signal**  and **Clock battery low**.

## Known limitations

- No lifetime energy totals: energy sensors reset daily (the IoTaWatt's own counting period).
- No faster power readings and no setting for the polling interval (30 seconds, and 5 minutes for diagnostics), to spare the device.
- Renaming an output on the IoTaWatt creates a new entity (see Unique IDs).
- A wrong value that is still inside the sanity limits is not caught.
- Restart reason, restart count and minimum free memory are not available from the device.
- Firmware differences: a diagnostic value may be *unknown* on older firmware.
- No services other than the optional Restart button. The IoTaWatt cannot be configured from Home Assistant.
- Statistics that already contain garbage are not repaired.

## Troubleshooting

- **Sensors often go unavailable.** Open the IoTaWatt's own **Status** page. If its running time keeps going back to a few minutes, the device is restarting. The cause is on the device side (power supply, Wi-Fi signal, memory). Compare the *Last restart*, *Wi-Fi signal* and *Free memory* sensors.
- **No diagnostic sensors.** Check that the first five minutes have passed, that the sensors are not in the disabled list, and that the library is `ha-iotawattpy` (an old `iotawattpy` left by older forks gives a repair notice; see [migrating-from-kuralabs.md](migrating-from-kuralabs.md#outdated-library)).
- **An output or input is missing.** Only sensors the IoTaWatt lists are created. Check that it is set up on the device, and that the sensor for its unit is not disabled.
- **A sensor shows unknown.** Look for "Ignoring impossible" in the log. If the value was real, please [report it](https://github.com/petervk/iotawatt_ha/issues/new/choose).
- **Restart button says it needs the admin password.** Open **Settings → Devices & services → IoTaWatt**, choose **Reconfigure** in the three-dot menu, and enter the *admin* username and password.
- **Report a problem** with the **Download diagnostics** file from the device page. It includes the firmware version, last restart, free memory, Wi-Fi signal, datalog delay, the number of failed polls in a row and the kind of the last error. Host, username, password, network name and MAC address are left out; sensor names are included.

## Removing the integration

1. Go to **Settings → Devices & services**, open **IoTaWatt**, and delete the entry (three-dot menu → **Delete**).
2. Optionally remove the integration in **Settings → Marketplace**, then restart. To go back to the built-in integration, see the [README](../README.md#going-back-to-the-built-in-integration).
3. Output sensors are not created by the built-in integration; delete them under **Entities** once nothing uses them.

## Documentation standard

Core integrations are documented on home-assistant.io. This fork is a custom integration, so its documentation is this repository, written to the same checklist (Home Assistant's [integration quality scale](https://contributors.home-assistant.io/core/quality-scale/) docs rules):

| Rule | Where |
| --- | --- |
| docs-high-level-description | [README](../README.md) |
| docs-installation-instructions, docs-removal-instructions | README, and above |
| docs-supported-devices | [Supported devices](#supported-devices) |
| docs-supported-functions | this page |
| docs-data-update | [Data updates](#data-updates) |
| docs-known-limitations | [Known limitations](#known-limitations) |
| docs-troubleshooting | [Troubleshooting](#troubleshooting) |
| docs-use-cases, docs-examples | [Use cases and examples](#use-cases-and-examples) |
| docs-actions | [Restart button](#restart-button) (no services) |
| docs-installation-parameters | [Setting up](#setting-up) |
| docs-configuration-parameters | no options flow: [Setting up](#setting-up) says nothing else can be set |
