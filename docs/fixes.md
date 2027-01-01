# Fixes over the built-in integration

These changes are independent of the unique IDs for outputs. Each could be proposed to Home Assistant core on its own; the restart fix and the password prompt are now in core.

## Statistics no longer jump after a restart (now in Home Assistant itself)

Home Assistant fixed this in its own integration in **2026.12.0**, and this fork now uses the same code. It is listed here because the fork still supports Home Assistant 2026.11, where the built-in integration has the problem.

**The problem.** The IoTaWatt energy sensors have the `total` state class, so Home Assistant needs a `last_reset` timestamp on every state to compile their long-term statistics (which feed the Energy dashboard). Before 2026.12.0, core only set `last_reset` when the first data update arrived, so the **first state written after Home Assistant started had no `last_reset`**. If that state was the last one of a five-minute statistics window, the next window saw the attribute appear, treated it as a counter reset and added the sensor's **entire reading** to the statistics sum: a one-off jump for every energy sensor at once, roughly one restart in ten. Seen on a real install: solar gained about 16.3 kWh and grid import 8.7 kWh in one five-minute window.

**How it is handled.** `last_reset` is set when the sensor is created and again on every update, so the first state already carries it. The fork adds two things on top of core: `last_reset` is only set on sensors with the `total` state class (Home Assistant refuses it on any other), and an impossible reset time is ignored (see the next section).

**How it is tested.** `tests/test_last_reset.py` runs Home Assistant's real recorder and statistics compiler through a restart and checks that the statistics sum does not jump.

**What it does not do.** It prevents new occurrences. It does not repair statistics that were already inflated.

## Rejecting impossible readings

> [!IMPORTANT]
> **The limits below are a guess.** They are not IoTaWatt specifications and were not checked against the hardware. They are deliberately set **far beyond any normal reading**, so a healthy installation should never come near them. If you ever see a rejection warning in the log for a reading that was real, please report it, because that means a limit is too low.

**The problem.** An unstable IoTaWatt can return impossible numbers, for example about -1e17 W or 9.7e18 Wh. The integration used to pass these straight through, and they then ruined power graphs, long-term statistics, the Energy dashboard and any helper built on the sensors (sums, Riemann integrals, costs).

**What happens now.** If a reading is beyond the limit for its type, that one sensor reports **unknown** for that update, and a warning is written to the log (at most once an hour per sensor). The next valid reading restores it. Other sensors are not affected. Negative readings stay allowed where they are real, such as power flowing back to the grid.

| Reading | Rejected when | How the limit was chosen (all guesses) |
| --- | --- | --- |
| Voltage | above 1,200 V | 600 V as a base number, doubled |
| Current | above 10,000 A | 5,000 A as a base number, doubled |
| Power, apparent power, reactive power | absolute value above 10.4 MW | 600 V x 5,000 A x 1.732 (three phase) = 5.2 MW, doubled |
| Energy (Wh) and reactive energy (VARh) | absolute value above 250 MWh | 5.2 MW for 24 hours = 125 MWh (the energy sensors reset daily), doubled |
| Frequency | below 0 Hz or above 100 Hz | mains is 50 or 60 Hz |
| Power factor | absolute value above 1.1 | a real power factor cannot exceed 1 |

The limits are each doubled on their own, so they are **not** consistent with each other as a product: 1,200 V x 10,000 A is much more than 10.4 MW. That does not matter in practice, because the garbage seen so far (around 1e17) is billions of times above every limit.

NaN and infinite values are rejected too, and so is anything that is not a number (true, false or a text). Sensors with no limit (any unit this integration does not know) are left alone.

**The reset time is checked too (energy sensors only).** Each energy reading comes with the time its daily count started (`last_reset`). If that time changed to something wrong, Home Assistant's statistics would see a counter reset and add the sensor's whole reading, even if the reading itself looked normal. So a reset time that cannot be read, is more than 48 hours in the past or is more than 15 hours in the future is rejected the same way: the sensor reports unknown for that update, and the last good reset time is kept. The window is wide because the IoTaWatt reports its own local time and its time zone is not known to the integration. **These two numbers are guesses as well**, and a wrong reset time inside the window (for example yesterday's midnight in place of today's) is not caught. Whether an unstable IoTaWatt ever sends a wrong reset time is not known; this is a precaution.

**What this does not do.**
- It does not repair statistics that already contain garbage.
- It does not stop the IoTaWatt from crashing or producing bad data; it only keeps the bad data out of Home Assistant.
- It does not catch a wrong value that is still inside the limits. A plausible but incorrect reading passes.
- Helpers built on the sensors (sum groups, Riemann integrals) will see unknown for the affected update. How they treat that depends on their own settings.

The limits live in `custom_components/iotawatt/limits.py` and are covered by `tests/test_limits.py`. The check is kept in its own small module so it could be proposed to core separately from the other changes in this fork.

## Keeping sensors that briefly vanish

> [!IMPORTANT]
> **The waiting time below is a guess.** It was not derived from how the IoTaWatt actually behaves. This problem was found by reading the code and reproduced in a test; it has not been seen on a real installation.

**The problem (also in core, for inputs).** On every update the IoTaWatt sends the list of its channels and outputs. A sensor missing from that list is treated as removed from the device, and its entity is deleted from Home Assistant. If an unstable IoTaWatt sends one incomplete list, the entities are deleted, and they do not come back until Home Assistant restarts or the integration is reloaded. In core this affects inputs; in this fork it would also affect outputs, because they have unique IDs.

**What happens now.** A sensor missing from the list is kept and shown as **unavailable**. If it is back on a later update, it simply continues. Only after it has been missing for **10 successful updates in a row (about 5 minutes)** is the entity deleted, which is what should happen when you really remove or rename a channel or output on the IoTaWatt. This applies to enabled sensors while Home Assistant runs; others stay until you delete them (see [Leftover sensors](entities.md#leftover-sensors)). A warning is written to the log when a sensor goes missing and when it is finally removed. A sensor that returns after being removed is created again without a restart.

**What changes for you.** After you remove or rename a channel or output on the IoTaWatt, an enabled old entity stays for about 5 minutes as unavailable before it disappears. Before, it disappeared at the next update.

## A changed unit is picked up without a restart

**The problem (also in core).** If an output or input was changed on the IoTaWatt to another unit (say Watts to VA), its sensor kept showing the old unit and device class with the new numbers, until Home Assistant restarted. Wrong data went into statistics without any sign (issue #195).

**What happens now.** When the unit changes, the sensor is loaded again with the right unit, device class and state class (`unit_change.py`). The change is seen when the channel list is next read, up to 10 minutes later, and acted on at the update after that.

**Damaged answers (issue #234).** The IoTaWatt sometimes answers with damaged data, and the library keeps what it read even when the update then fails. So a changed unit, or a new sensor, is only acted on after **two successful updates in a row** agree on it (about 30 seconds apart; two is a guess that one bad answer does not repeat). Meanwhile a sensor whose unit looks different is unavailable, and a new input or output appears one update later than it otherwise would.

- An **output** keeps its entity, name and history. Home Assistant may show its "units changed" notice for the statistics, which is right here.
- An **input's** unique ID includes the unit, as in core, so it gets a new entity. The old one stays, unavailable.
- The **energy sensor** of something no longer in Watts becomes unavailable. It is not deleted, and returns if the unit goes back to Watts.

**Limits.** Like any sensor, a new entity for a unit that is off by default (such as Volts or VA) starts disabled. An entity you already have stays enabled or disabled as it was. Delete leftovers by hand under **Settings → Devices & services → Entities**.

**How it is tested.** `tests/test_unit_change.py`, against the fake IoTaWatt: an output changed to VA keeps its registry entry and never shows the new number with the old unit; its energy sensor is unavailable (also after more polls than a missing sensor is held) and returns; an input changed from Volts to Watts and from Watts to Volts; and a series list with one entry missing for one update leaves no extra sensors. `tests/test_garbage_bugs.py`: a wrong unit read during a failed update does not stick.

## One retry before sensors go unavailable

**The problem (also in core).** The integration asks the IoTaWatt for new readings every 30 seconds. If one request fails (a dropped Wi-Fi packet, a timeout, a garbled answer), the whole update fails and **every** IoTaWatt sensor shows unavailable until the next update 30 seconds later. Helpers built on the sensors (sums, roll-ups, costs) see that gap. On a real install with a weak Wi-Fi signal this happened several times a week, each time for about 31 seconds.

**What happens now.** If a request fails, the update is tried **once more after 2 seconds**. If the second try works, the update succeeds with fresh readings and nothing goes unavailable. If it fails too, the sensors go unavailable exactly as in core. Old readings are never shown as current: this follows Home Assistant's rule that sensors must be unavailable when the device cannot be read.

**What changes for you.** An update is 4 to 5 small requests to the IoTaWatt. When one of them fails, the whole update is repeated once, so the IoTaWatt gets those few requests a second time; when everything works, nothing changes. A failed update now takes about 2 seconds longer before the sensors go unavailable. Recovered retries are logged at debug level only; enable debug logging for `custom_components.iotawatt` to see them.

**How it is tested.** `tests/test_retry.py`: one failure is retried and gives fresh values; two failures make the sensors unavailable and the next good update restores them; a healthy update makes exactly one request.

## Waiting longer while the IoTaWatt keeps failing

> [!IMPORTANT]
> **The numbers (3 failed updates in a row, 2 minutes at most) are guesses.** They were not measured on a device.

**The problem (also in core).** Home Assistant asks again every 30 seconds however many updates in a row have failed. A device that is rebooting or on a very weak Wi-Fi signal gets a request, plus the retry above, twice a minute for as long as it is down.

**What happens now.** After **3 failed updates in a row** the wait before the next update doubles: 60 seconds after the third failure, then 120 seconds, which is the longest. The first update that works puts it back to 30 seconds at once.

**What changes for you.** Short dropouts (one or two failed updates) behave exactly as before. In a long outage the IoTaWatt is asked less often, and after it comes back the sensors can stay unavailable for up to 2 minutes (before: 30 seconds). Nothing is lost: the energy totals are filled in from the IoTaWatt's own log at the next good update, from the time of the last good one. Power readings during the outage are not recorded, with or without this change, because the IoTaWatt cannot give them afterwards.

**How it is tested.** `tests/test_backoff.py`: the wait goes 30, 30, 60, 120, 120, 120 seconds over six failures; one good update goes back to 30 seconds; failures separated by good updates never slow polling.

## An unplugged IoTaWatt is not logged as an error

**The problem (also in core).** When the IoTaWatt stops answering (unplugged, rebooting, Wi-Fi down), Home Assistant wrote an error to the log, although this is an expected state, not a fault in the integration. The quality scale's *log-when-unavailable* rule asks for one plain line when the device goes away and one when it is back.

**What happens now.** A device that does not answer raises Home Assistant's `UpdateFailedUnreachable`. From Home Assistant 2026.12 the log gets one **info** line ("... is unavailable: The IoTaWatt does not answer") on the first failure and one when it recovers. On 2026.11, which lacks that class, behaviour is as before (one error line). The same applies to the 5-minute status read when it is skipped because the power poll is failing.

**What changes for you.** Only the log level of that line. Sensors, retries and waiting times are unchanged.

**How it is tested.** `tests/test_unload_and_logging.py` (one info line for a run of failed polls, one line on recovery) and `tests/test_deprecations_2026_12.py`.

## Asking for the new password (now in Home Assistant itself)

Home Assistant's own integration does this from **2027.1**, and this fork now uses the same code and texts. It is listed here because the fork still supports older versions of Home Assistant, where the built-in integration has the problem. The first version was adapted from [`darek-margas/iotawatt_ha`](https://github.com/darek-margas/iotawatt_ha) (Apache License 2.0).

**The problem.** If authentication is turned on in the IoTaWatt and its password is changed, the built-in integration before 2027.1 keeps sending the old one. Every update fails, the sensors stay unavailable, and the only way out is to remove the integration and add it again.

**What happens now.** When the IoTaWatt rejects a reading because of the username or password, the integration checks by logging in again. If that is rejected too, polling stops and Home Assistant shows a **Re-authenticate** notice under **Settings → Devices & services**. Entering the current username and password saves them and restarts the integration; the sensors and their history are unchanged. The same notice appears if the password was already wrong when Home Assistant started. If the login is still accepted, or the IoTaWatt cannot be reached for the check, it counts as a failed update and the next one tries again.

**What the fork adds.** Two of its other fixes also apply here: a rejected reading is first [tried once more](#one-retry-before-sensors-go-unavailable), so a single stray rejection does not interrupt anything, and the notice [refuses a different IoTaWatt](#refusing-a-different-iotawatt).

**How it is tested.** `tests/test_reauth.py`: a password change while running and before startup both start the notice, a single rejection or a login that is still accepted does not, and the notice refuses a wrong password and saves the right one. `tests/test_coordinator_edges.py`: an IoTaWatt that cannot be reached for the check does not start the notice. `tests/test_fake_device.py` runs the whole path against the fake IoTaWatt with a real digest password (no mocks): a password changed while running, and one changed before startup, each start the notice, and the new password brings all sensors back.

## Changing the address or login

**The problem.** The built-in integration has no way to change the host or login of an existing entry. After a new router or a fixed-address change, the only way out is to remove the integration and add it again, which loses the entity names and customisations.

**What happens now.** **Reconfigure** (three-dot menu of the entry) shows the host, the username and an empty password field. An empty password keeps the stored one (only for the same username), so a new address needs nothing else. The login can be changed even if the stored one still works, for example from *user* to *admin* for the Restart button. Emptying the username removes the stored login. The stored password is never shown. If the device rejects the login, the form says so and nothing is saved. It saves only if the same device answers (the MAC address must equal the entry's unique ID); a different IoTaWatt is refused, and Reconfigure can't attach entities to the wrong device. The entry's unique ID, entities and history are kept, and the integration reloads. A name you gave the entry is kept; only a name that is still the old address follows the new one (the built-in integration has no Reconfigure to compare with).

An entry made before unique IDs has none until it first starts successfully, which it can't if the device has moved. Reconfigure accepts it and gives it the device's MAC address. If the entry still has entities, their unique IDs (which start with the MAC address) must match, so a different IoTaWatt is still refused; an entry with no entities accepts whichever device answers. If another entry already holds that MAC address, the change is refused.

**How it is tested.** `tests/test_reconfigure.py`: a new address for the same device is saved and reloads, a working login can be swapped for another, the login can be removed only if the device allows it, the password is never filled in, an unreachable host and a wrong password show errors and change nothing, a different device is refused with either the stored or a newly typed login, and an entry without a unique ID can be reconfigured, but not to another device or one already set up. `tests/test_setup_forms.py`: a chosen name is kept and an address-as-name follows.

## Typing or pasting the address

**The problem.** People copy the address from their browser. The built-in integration passes the text on unchanged, so `http://iotawatt.local/` only says "Failed to connect", and a stray space says "Unexpected error".

**What happens now.** Setup and Reconfigure remove surrounding spaces, a leading `http://` and a trailing `/`, and store the bare host (with its port, if given). `https://`, a path or anything else that is not a host gets a message saying what to enter, and nothing is sent to it.

**How it is tested.** `tests/test_setup_forms.py`, on both forms.

## Refusing a different IoTaWatt

**The problem.** If the stored address comes to belong to another IoTaWatt (two devices swapping DHCP addresses, or a replaced unit), the built-in integration loads it anyway. The other device's sensors appear under the entry, the first device's become unavailable, and nothing says why. The password prompt accepts a different device too.

**What happens now.** When the integration connects, it compares the device's MAC address with the entry's unique ID (ignoring upper and lower case). If they differ, setup stops before reading any sensors or creating or renaming any entity, the entry shows why, and Home Assistant keeps retrying, so it recovers by itself once the address is right again (for example when discovery corrects it). The password prompt refuses a different device and saves nothing; for an entry without a unique ID it makes the same entity check as Reconfigure. No request is added. An entry without a unique ID, or a device that reports no MAC address, loads as before.

**Limit.** The check happens when the integration connects (startup, reload, or after a new password). An address that changes hands while the integration is running is only noticed at the next one; checking on every poll would cost the IoTaWatt an extra request each time.

**How it is tested.** `tests/test_wrong_device.py`, against the fake device; the password prompt of an entry without a unique ID in `tests/test_setup_grid.py`.

## Finding the IoTaWatt on the network

**The problem.** The built-in integration never finds the device by itself: you have to know its address, and if the router hands out a new address the entry stops working until you fix it by hand.

**What the firmware announces.** Read from the firmware source (`WiFi.cpp`, `Setup.cpp`, firmware 02_08_03): the device uses its device name (default `IotaWatt`, changeable on its web page) as its DHCP host name, and as its mDNS and LLMNR name, and registers one mDNS service, `_http._tcp` on port 80. It adds no extra mDNS text records, so an mDNS announcement carries no MAC address. The fork matches both announcements in `manifest.json`: DHCP host name `iotawatt*` and mDNS service `_http._tcp` named `iotawatt*`. It also asks Home Assistant to watch for DHCP requests from the MAC address of an IoTaWatt that is already set up (`registered_devices`), so a renamed device is still followed to a new address.

**What happens now.** Home Assistant offers a found device as a discovered entry. The integration first checks that it answers (one small request), then asks for confirmation, and asks for the login if the device wants one. A DHCP announcement carries the MAC address, which is the entry's unique ID; for an mDNS announcement the MAC is read from the device. If that MAC already has an entry, nothing new is offered and the entry's host is updated to the new address, so a changed address fixes itself (discovery-update-info). The discovered card is titled with the address, for example *IoTaWatt (192.168.1.50)*, so two devices can be told apart.

A device with a login does not give its MAC to an mDNS lookup. It is then recognised by address: nothing is offered if an entry's host is the announced IP address or mDNS name, or a name that resolves to that IP address. An entry made before unique IDs that has not loaded since is recognised by address too, with or without a login, unless its entities show that it belongs to a different device. While a card is waiting at that address, further mDNS announcements add no second one. A device that answers with something unexpected is not offered; the next announcement tries again, and the log has the details.

A waiting discovered card does not stop you from adding the device another way (**Add integration**, or the other card when both DHCP and mDNS found it), and adding it closes the leftover card. Before this, it was refused with "already in progress"; only automatic discovery is refused that way now. **Reconfigure** pointed at a different device that is waiting as discovered says it is the wrong device. When Reconfigure or an announcement moves an entry to the address of a waiting card, the card is closed. A card whose device turns out to be already set up never replaces that entry.

**Limits.** With a login, an mDNS announcement alone cannot tell which device moved: after a change of address a card is shown, and finishing it (with the login) updates the existing entry's host. DHCP announcements carry the MAC and update the host by themselves. Also with a login: a different device that takes over an address an entry still points at is not offered by mDNS (add it by hand); a device already set up and ignored as a DHCP-discovered card can be offered again by mDNS; and if the mDNS card comes first and DHCP follows, two cards show (finishing either removes both). A **new** device renamed to something that does not start with `iotawatt` is not found; add it by hand as before. Once it is set up, its new address is picked up from DHCP whatever its name (not from mDNS). Discovery only runs while the device announces itself (at boot, on DHCP renewal and on mDNS refresh).

**How it is tested.** `tests/test_discovery.py`: a found device (DHCP and mDNS) is offered, confirmed and added with its MAC as unique ID, also with a login; a known device at a new address keeps its entry and gets the new host; an unreachable or vanished device is not offered; a wrong login shows the error; a configured device with a login is not offered again (by address, mDNS name or a name that resolves to it), repeated announcements give one card, and an unexpected answer shows none; a device with a waiting card can be added by hand or from the other card, and no card is left over; another device's card stays; the manifest lists the matchers; a set-up device with another DHCP name gets its new address. `tests/test_reconfigure.py` covers Reconfigure with a discovered other device. `tests/test_setup_forms.py` checks the card titles, including the password request's. `tests/test_setup_grid.py` runs every setup step in every situation, including old entries and leftover cards.

## The same IoTaWatt can't be added twice

**The problem.** The setup flow gave each entry no unique ID, so the same IoTaWatt could be added again (for example once by name and once by IP address), giving duplicate sensors.

**What happens now.** When a new IoTaWatt is added, its MAC address (read from the device while checking the connection) becomes the entry's unique ID. Adding a device that is already set up stops with "already configured". Entries added before this change get the same ID the next time they load (`async_set_entry_unique_id` in `migrate.py`); setup never fails because of it. If two old entries point at the same device, the first to load takes the MAC. The other is not set up (`duplicate.py`): it stops after the one read that shows which device it is, and a repair notice under **Settings** names both. Before, it loaded, Home Assistant refused most of its sensors, and it still polled the device every 30 seconds.

**What changes for you.** If you see the notice, remove one of the two entries; the other starts by itself. Nothing is deleted for you. If you only disable one, reload the other from its three-dot menu. An ignored or disabled entry does not count as a second one.

**How it is tested.** `tests/test_config_flow.py`: a new entry's unique ID is the device's MAC, the same device under another host name is refused, and two different devices are both added. `tests/test_entry_unique_id.py`: an old entry without an ID loads and gets the MAC, an entry that has one is untouched, a device that reports no MAC still loads, and with two old entries for one device only one loads, the repair names both, removing either clears it and leaves a working entry, and a disabled or ignored entry does not stop the other.

## Gentler polling (a stopgap until the library does it)

> [!NOTE]
> **This belongs in the [ha-iotawattpy](https://github.com/home-assistant-libs/iotawattpy) library**, which Home Assistant's built-in integration uses too, and it has been suggested there. If the library makes these changes, this fork drops its own copy: delete `custom_components/iotawatt/gentle.py`, its test, and the `build_api` call in `coordinator.py`.

> [!IMPORTANT]
> **The two numbers below (10 minutes, 0.2 seconds) are guesses.** They were not measured on a device. Whether this reduces crashes is not known yet.

**The problem (also in core).** Every 30 seconds the library asks the IoTaWatt four or five things in a row. Two of them are lists that only change when you edit the IoTaWatt's setup: the status of its inputs and outputs, and the list of its series. The IoTaWatt runs on a small chip with little memory, and on one unstable device a third of the crashes that could be traced happened while it was answering that status request. Other projects that read the IoTaWatt (plugins for Gladys and Jeedom, a Python data library) read these lists rarely and space their requests out.

The library also trusts the shape of every answer. One of those projects found that the IoTaWatt occasionally sends rows with the wrong number of values. If a row is too long, the values are still taken by position, so a shifted row could put values on the wrong sensors without any error.

**What happens now.**
- The two lists are read **every 10 minutes** instead of every 30 seconds. They are read sooner after a failed update, and at the next update after a list changed, so a one-off incomplete list is checked again straight away instead of being kept for 10 minutes. Changed means a different channel, name or unit: the status answer also carries live readings, which differ on almost every read. From 2.5.0 to 2.11.1 those counted too, so on a real IoTaWatt both lists were read on every update after the first 10 minutes (issue #239). After you rename or add a channel or output on the IoTaWatt, it appears in Home Assistant within about 10 minutes.
- Requests are spaced **at least 0.2 seconds apart**.
- The two lists must have the expected shape, with a series for every input. A list that does not, or an answer with bytes that are not text, counts as a garbled answer too: it is retried, and repeated ones count towards the longer wait, instead of failing with an unexpected error.
- A Wi-Fi status of the wrong shape, or a name with a character that cannot go in a query address, is a garbled answer as well. While adding or reconfiguring the integration, such a Wi-Fi status shows as *failed to connect*.
- Every row of a query answer must have exactly one value per series asked for. A garbled row, or an error message in place of rows, makes the update fail like a dropped connection, so the retry above tries again (with fresh lists).

**What changes for you.** Two requests fewer per update most of the time, and an update takes up to about a second longer. If the loaded library is older or different and lacks the methods this relies on, the integration polls exactly as before.

**How it is tested.** `tests/test_gentle.py`: the lists are reused and read again after 10 minutes, after a failure, and after a change; rows that are too long or too short and error messages are refused; requests are spaced; readings that move between updates do not cause a re-read, while a changed name or unit still does (against the recorded device); an old library is used unchanged; and end to end, a garbled answer is retried with fresh lists and the update succeeds. `tests/test_garbled_answers.py`: bytes that are not text, `null` inputs and outputs, and fewer series than inputs are each retried once, and repeated ones slow the polling without logging a trace. `tests/test_garbage_bugs.py`: a damaged Wi-Fi status and an unprintable name are not logged as unexpected errors.

## One request fewer at startup

**The problem (also in core).** When the integration starts, it asks the IoTaWatt for its status page (to check the login and read the MAC address). The library then asks for the very same page again at its first update, because it does not remember that it has just done so.

**What happens now.** The integration tells the library it already has the MAC address, so the page is read once. Startup sends one request fewer, which also saves one 0.2 second wait (see "Gentler polling"), about 0.2 seconds in all. If the loaded library does not have that flag, nothing changes.

**How it is tested.** `tests/test_fake_device.py`: setup against the fake IoTaWatt reads `/status?wifi=yes` exactly once.

## Reactive energy statistics from 2.11.0 and 2.11.1

The reactive energy (VARh) sensors are set up as in the built-in integration: no device class, state class `measurement`, unit `VARh`. The value is the reactive energy **since the previous reading** (about 30 seconds), not a running total.

2.11.0 and 2.11.1 used Home Assistant's `reactive_energy` device class (unit `varh`). That class only allows running totals, so Home Assistant logged a warning for every enabled VARh sensor (issue #193).

**Migration.** Home Assistant treats a changed unit, even in spelling, as a different one and shows a "units changed" notice for any sensor with recorded statistics. At setup `reactive_energy.py` renames this entry's VARh statistics that are recorded as `varh` back to `VARh`; history is kept as it is. It checks only when the device has a VARh sensor, and once a check has succeeded it does not check again. A database error is logged, setup carries on and the next start tries again (issue #198). Delete the module once nobody upgrades from 2.11.x. One limit: after going back to 2.11.x and upgrading again, the check does not repeat; use Home Assistant's notice to update the unit.

**How it is tested.** `tests/test_reactive_energy.py`, with the real recorder: the sensor has no device class, unit `VARh` and logs no warning; statistics recorded as `varh` keep their values and are now `VARh`; statistics already in `VARh` are untouched; statistics validation reports no issue in either case; other sensors' statistics are untouched; a failing lookup does not stop setup; there is no lookup without a VARh sensor or after it has been done. It also checks that no sensor description pairs a device class with a state class Home Assistant does not allow.

## Device diagnostic sensors (an addition, not a fix)

This shows how the IoTaWatt itself is doing, so a restart or a weak Wi-Fi link is visible in Home Assistant without opening the device's own pages. Code: `device_status.py`, `diagnostic_entities.py`, `binary_sensor.py`, `retired.py`; the core-derived `sensor.py` only has one added call.

**Sensors** (category *Diagnostic*, on the IoTaWatt's device page):

| Sensor | Meaning | Enabled by default |
| --- | --- | --- |
| Last restart | When the device last started. It changes only when the IoTaWatt restarts, so its history is a restart log. | yes |
| Connection (on/off) | On while the last 30-second power poll reached the device; **off** (not unavailable) while it cannot be reached, so the history records every outage. Uses no extra requests. | yes |
| Wi-Fi connected since | When the device's current Wi-Fi link came up (the `connecttime` value). It changes whenever the Wi-Fi drops and reconnects, even if the device did not restart, so its history is a Wi-Fi reconnect log. | yes |
| Wi-Fi network | Name (SSID) of the network the device is on. A change shows it joined another access point or network. | yes |
| IP address | The device's address. A 169.254.x.x address means it has no address from the router. | yes |
| Wi-Fi signal | Signal strength in dBm (closer to 0 is better; about -70 or lower is weak). | yes |
| Free memory | The device's free working memory in bytes (the `stack` value of its status page). A falling trend before a restart points to a memory problem. | yes |
| Datalog delay | Seconds since the device last wrote to its one-minute log. Normally under about 70. Much higher means the log has stalled. | yes |
| Clock battery low | On if the device's clock backup battery is low. | yes |
| Line frequency | Mains frequency measured by the device. | no |
| History datalog size | Size of the one-minute log file on the SD card. Attributes: `oldest_record` (how much history the card holds), `current_log_size` (the 5-second log) and `other_logs` (one size per integration log the device has). | no |
| Cycle rate | The device's own sampling statistic (`cyclerate`). A sharp drop means the device is busy. Attribute: `channel_rate` (`chanrate`). Their exact unit is not documented. | no |
| *name* uploader status | One per uploader (Emoncms, Influx, PVOutput) that is set up: running or stopped. Attribute: `message`, the last error text, only when there is one. Nothing is created when no uploader is set up. | no |
| *name* uploader last post | Time of the last successful post. Its own sensor because "has it posted lately" is what an automation asks. | no |

**Folded away after 2.9.x.** Versions 2.8.0 to 2.9.x had more entities that overlapped or never change. They were removed: *Uptime* (it is "now minus Last restart"), *Current datalog delay* (the same clock lag as Datalog delay), *Current datalog size*, *History datalog start* and the per-integration *datalog size* sensors (now attributes of History datalog size), *Wi-Fi channel* (now an attribute of Wi-Fi network), *Channel rate* (attribute of Cycle rate), and the uploader *message* sensor (attribute of the uploader status). The settings that never change are no longer entities: *Update channel*, *Time zone offset*, *Daylight saving allowed*, *Admin password set*, *User password set* and *Local access without password* are in the **Download diagnostics** file under `device_settings`. Home Assistant's rule of thumb was followed: attributes for slowly changing details, entities for values whose history matters. On the first start of the release that contains this change, `retired.py` deletes the old entries from the entity registry (only those, only for this integration); an automation or dashboard that used one of them needs changing. Almost all were off by default and only a few days old.

The firmware version is shown as the device's software version and follows each status read; an unknown version leaves the last one shown. The device page's **Visit** link is `http://<host>`. The diagnostics download lists the device's health from the last status read, whether that read worked, the failed polls in a row and the kind of the last error. Error messages are left out because they can contain the address. Tests: `tests/test_device_status.py`, `tests/test_diagnostics.py`.

**Cost on the device.** One request every 5 minutes (`/status?stats=yes&wifi=yes&datalogs=yes&uploaders=yes&device=yes&passwords=yes`), separate from the 30-second power poll. The answer is a few hundred bytes to about a kilobyte. That is every `/status` part the firmware (02_08_04, `handleStatus` in `webServer.cpp`) offers except `inputs` and `outputs`, which the library already reads every 30 seconds. The `/command` requests are never used. The request is skipped while the power poll is failing, so a struggling device is not asked for more, and it is never retried. When the power poll works again after a failure, the status is read once straight away, so *Last restart* and the other sensors do not wait for the next 5-minute read. If the last status request was less than 2 minutes earlier, that read waits until the 2 minutes are up, and is dropped if the power poll fails again in the meantime, so a device that keeps dropping in and out is asked at most once every 2 minutes. The next regular read is 5 minutes after it. If a read fails, the diagnostic sensors show *unavailable* and the power sensors are not affected. The 5 minutes and 2 minutes are guesses.

**What it cannot show.** The *reason* for a restart, a restart count, the lowest free memory since boot, and which access point (BSSID) the device joined: the status page does not report them (checked on firmware 02_08_03 with `/status` and its stats, wifi and datalogs parts; the `all=yes` option does nothing). A change of *Wi-Fi network*, *Wi-Fi signal* or *Wi-Fi connected since* shows a move between access points. The device only records the restart reason in its message log (`iotamsgs.txt`), which this integration never reads because a large read can crash the device.

**Notes.** The Wi-Fi values come from the same request, so no extra load. The status keys were read from a real IoTaWatt on firmware 02_08_03; other firmware versions may differ, and a missing or impossible value (for example a clock that has not found the time yet) shows as *unknown*. The sensors need the library's connection object; with a library that lacks it, they are simply not created.

**Restart button (off by default).** `button.py` adds a *Restart* button (category Configuration) that sends the device's own `/command?restart`. It is disabled until the user enables it in the entity settings, needs the IoTaWatt's admin login (a refusal shows as an error naming the admin password), and its four error messages are translatable (`exceptions` in `translations/en.json`, checked in `tests/test_device_status.py`), and sends one request only when pressed. Home Assistant has no confirmation step of its own for a button; to avoid accidental presses, put it on a dashboard with a *button card* whose tap action has `confirmation` turned on, or call it from an automation. The other `/command` actions (disconnect Wi-Fi, delete logs, calibration samples) are deliberately not offered.

**Not tested on a real device yet.** The uploader, device and passwords parts were read from the firmware source, not from Peter's device (which has no uploader set up; it answers `[]`). Parts a firmware version does not send simply show *unknown* or are not created.

**Impossible numbers.** An unstable IoTaWatt can send garbage here too. Every number below is checked, and one outside its limits (or NaN or infinite) shows as *unknown* until a good answer arrives, and so does a text longer than 255 characters, which Home Assistant cannot store. The entity is still created. **All of these limits are guesses**, set far beyond what a real device reports; they are in `limits.py`.

| Status value | Kept when |
| --- | --- |
| Every time (device clock, last restart, Wi-Fi connected since, datalog first and last record, uploader last post) | from 2020-01-01 to one day ahead of Home Assistant's clock |
| Run time since restart | 0 to 315,360,000 seconds (10 years) |
| Free memory | 0 to 1,000,000 bytes |
| Line frequency | 0 to 100 Hz |
| Cycle rate, channel rate | 0 to 100,000 |
| Wi-Fi signal | -150 to -1 dBm |
| Wi-Fi channel | 1 to 200 |
| Datalog size | 0 to 1 TB |
| Datalog record interval | 0 to 86,400 seconds (one day) |
| Time zone offset | -14 to +14 hours |

The datalog delay is the device clock minus the last History record, so the time limits bound it; a record newer than the clock counts as no delay.

**How it is tested.** `tests/test_device_status.py`: each limit at its edge and just outside, garbage in every number at startup (all entities still created) and after it, values and units, device and unique IDs, disabled-by-default sensors, one request per interval, none while the power poll fails, one read after it recovers (`tests/test_status_recovery.py`, counting requests to the fake device: right away, delayed when the last one was recent, none while failing again or after unload), setup unaffected by a failed status read, nonsense values, the Wi-Fi details, and the connection sensor (on, off while polls fail, back on, and present even when the status read failed). The extra parts: every part read with literal values, nonsense in them, the request asks for exactly those parts, all new entities created disabled, their values and attributes once enabled, an uploader that appears in a later answer, and the retired entities being deleted on start while everything else is kept. `tests/test_diagnostics.py`: the `device_settings` section, without the address, network name or MAC address. The restart button: off by default, sends exactly one `/command?restart` when pressed, and shows an error when refused or unreachable.
