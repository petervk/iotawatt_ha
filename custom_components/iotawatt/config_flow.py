"""Config flow for iotawatt integration."""

from collections.abc import Mapping
import logging
import socket
from typing import Any, cast, override

from iotawattpy.iotawatt import Iotawatt
import probatio
from yarl import URL

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, httpx_client
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import CONNECTION_ERRORS, DOMAIN
from .unique_id import is_other_device

_LOGGER = logging.getLogger(__name__)


async def read_device(
    hass: HomeAssistant, data: dict[str, str]
) -> tuple[dict[str, str], str | None]:
    """Connect to the device; return any errors and the device's MAC address."""
    # The library's annotation names ``httpx``; Home Assistant now hands out an
    # ``httpx2`` client, which the library uses the same way.
    iotawatt = Iotawatt(
        "",
        data[CONF_HOST],
        cast("Any", httpx_client.get_async_client(hass)),
        data.get(CONF_USERNAME),
        data.get(CONF_PASSWORD),
    )
    try:
        is_connected = await iotawatt.connect()
    # Fork change: the library raises the last two for a garbled Wi-Fi status
    # (docs/fixes.md).
    except (*CONNECTION_ERRORS, AttributeError, TypeError):
        return {"base": "cannot_connect"}, None
    except Exception:
        _LOGGER.exception("Unexpected exception")
        return {"base": "unknown"}, None

    if not is_connected:
        return {"base": "invalid_auth"}, None

    # Fork change: the MAC address identifies the device (docs/fixes.md).
    return {}, getattr(iotawatt, "_macAddress", "").upper() or None


def _host_name(host: str) -> str:
    """Return a host without port or trailing dot, in lower case."""
    try:
        name = URL(f"http://{host}").host or host
    except ValueError:
        name = host
    return name.rstrip(".").lower()


def _clean_host(typed: str) -> tuple[str, str | None]:
    """Return a typed or pasted address as a bare host, or what is wrong with it.

    Fork change (docs/fixes.md): the library puts the host after ``http://``, so
    a copied web address would only give "failed to connect".
    """
    host = typed.strip()
    scheme, separator, rest = host.partition("://")
    if separator:
        if scheme.lower() == "https":
            return host, "https_not_supported"
        if scheme.lower() == "http":
            host = rest
    host = host.rstrip("/")
    if not host or any(char in "/?#@" or char.isspace() for char in host):
        return host, "invalid_host"
    return host, None


async def validate_input(hass: HomeAssistant, data: dict[str, str]) -> dict[str, str]:
    """Validate the user input allows us to connect."""
    errors, _ = await read_device(hass, data)
    return errors


class IOTaWattConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for iotawatt."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._data: dict[str, Any] = {}
        self._discovered = False

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        if user_input is None:
            user_input = {}

        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_HOST, default=user_input.get(CONF_HOST, "")
                ): str,
            }
        )
        if not user_input:
            return self.async_show_form(step_id="user", data_schema=schema)

        host, problem = _clean_host(user_input[CONF_HOST])
        if problem:
            return self.async_show_form(
                step_id="user", data_schema=schema, errors={CONF_HOST: problem}
            )
        user_input = {CONF_HOST: host}

        errors, mac = await read_device(self.hass, user_input)
        if not errors:
            await self._async_use_device_id(mac)
            return await self._async_add_device(user_input)

        if errors == {"base": "invalid_auth"}:
            self._data.update(user_input)
            return await self.async_step_auth()

        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def _async_use_device_id(
        self, mac: str | None, *, raise_on_progress: bool = False
    ) -> None:
        """Use the device's MAC as the unique ID; stop if it is already set up.

        A device found on the network that is already set up gets its address
        updated (discovery-update-info), so a changed IP never needs a manual fix.

        Only automatic discovery sets ``raise_on_progress``: it must not add a
        second card, while someone adding the device must not be stopped by one.
        """
        if mac:
            await self.async_set_unique_id(mac, raise_on_progress=raise_on_progress)
            if self._discovered:
                await self._async_close_stale_cards(mac, self._data[CONF_HOST])
            updates = {CONF_HOST: self._data[CONF_HOST]} if self._discovered else None
            self._abort_if_unique_id_configured(updates=updates)

    # Fork addition (docs/fixes.md, "Finding the IoTaWatt on the network"): the
    # firmware announces its device name as DHCP host name and as an mDNS
    # "_http._tcp" service, so Home Assistant can offer a device it finds.
    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle a DHCP request from an IoTaWatt, by name or a known MAC."""
        mac = discovery_info.macaddress.upper()
        await self.async_set_unique_id(mac)
        await self._async_close_stale_cards(mac, discovery_info.ip)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        return await self._async_start_discovery(discovery_info.ip, mac, set())

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle the device's mDNS announcement (it carries no MAC address)."""
        name = _host_name(discovery_info.hostname)
        return await self._async_start_discovery(discovery_info.host, None, {name})

    async def _async_start_discovery(
        self, host: str, mac: str | None, names: set[str]
    ) -> ConfigFlowResult:
        """Check that a found device answers, then offer it."""
        self._discovered = True
        self._data = {CONF_HOST: host}
        errors, read_mac = await read_device(self.hass, self._data)
        if errors and errors != {"base": "invalid_auth"}:
            return self.async_abort(reason=errors["base"])
        if not errors:
            mac = mac or read_mac
            await self._async_use_device_id(mac, raise_on_progress=True)
        # Fork change: an entry from before unique IDs has no ID to match, and
        # without the login the device may hide its MAC, so also recognise a
        # configured device by address (docs/fixes.md).
        if await self._async_is_configured_at({host, *names}, mac):
            return self.async_abort(reason="already_configured")
        # No await from here to the form, so two announcements can't both pass.
        if errors and not mac and self._async_cards_for({host}):
            return self.async_abort(reason="already_in_progress")
        # Fork change: "name" titles the card (flow_title). Home Assistant gives
        # its own cards, such as the password request, only a "name".
        self.context["title_placeholders"] = {
            "host": host,
            "name": f"IoTaWatt ({host})",
        }
        return await self.async_step_discovery_confirm()

    async def _async_is_configured_at(self, found: set[str], mac: str | None) -> bool:
        """Return whether an entry points at a found device.

        An entry known to be for a different MAC does not count, by its unique ID
        or, for one from before unique IDs, by its entities.
        """
        for entry in self._async_current_entries(include_ignore=False):
            if mac and entry.unique_id and entry.unique_id != mac:
                continue
            if (
                mac
                and not entry.unique_id
                and not self._matches_registered_entities(entry, mac)
            ):
                continue
            if found & await self._async_addresses(entry.data[CONF_HOST]):
                return True
        return False

    async def _async_addresses(self, host: str) -> set[str]:
        """Return a typed host as a name, plus the IP addresses it resolves to."""
        name = _host_name(host)
        try:
            results = await self.hass.async_add_executor_job(
                socket.getaddrinfo, name, None
            )
        except OSError:
            return {name}
        return {name, *(str(result[4][0]) for result in results)}

    def _async_cards_for(self, addresses: set[str]) -> list[str]:
        """Return the IDs of other flows offering a device at these addresses."""
        return [
            flow["flow_id"]
            for flow in self._async_in_progress()
            if flow["context"].get("title_placeholders", {}).get("host") in addresses
        ]

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding a device that was found on the network."""
        if user_input is None:
            return self.async_show_form(
                step_id="discovery_confirm",
                description_placeholders={CONF_HOST: self._data[CONF_HOST]},
            )
        errors = await validate_input(self.hass, self._data)
        if errors == {"base": "invalid_auth"}:
            return await self.async_step_auth()
        if errors:
            return self.async_abort(reason="cannot_connect")
        # Fork change: an entry may have taken this ID while the card waited, and
        # creating a second one would replace it (docs/fixes.md).
        self._abort_if_unique_id_configured()
        return await self._async_add_device(self._data)

    async def async_step_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Authenticate user if authentication is enabled on the IoTaWatt device."""
        if user_input is None:
            user_input = {}

        data_schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_USERNAME, default=user_input.get(CONF_USERNAME, "")
                ): str,
                probatio.Required(
                    probatio.Secret(CONF_PASSWORD),
                    default=user_input.get(CONF_PASSWORD, ""),
                ): str,
            }
        )
        if not user_input:
            return self.async_show_form(step_id="auth", data_schema=data_schema)

        data = {**self._data, **user_input}

        errors, mac = await read_device(self.hass, data)
        if errors:
            return self.async_show_form(
                step_id="auth", data_schema=data_schema, errors=errors
            )

        await self._async_use_device_id(mac)
        return await self._async_add_device(data)

    async def _async_add_device(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Create the entry and close other cards waiting for the same address.

        Home Assistant closes other flows with the same unique ID itself. A card
        from mDNS for a device with a password has no MAC yet, so match its address,
        also when the device is added by name.
        """
        await self._async_close_cards(data[CONF_HOST])
        return self.async_create_entry(title=data[CONF_HOST], data=data)

    async def _async_close_cards(self, host: str) -> None:
        """Close other cards offering a device at this address."""
        if self._async_in_progress():
            addresses = {host, *await self._async_addresses(host)}
            for flow_id in self._async_cards_for(addresses):
                self.hass.config_entries.flow.async_abort(flow_id)

    async def _async_close_stale_cards(self, mac: str, host: str) -> None:
        """Close cards at the address an entry is about to be moved to.

        Fork change (docs/fixes.md): call before an announcement updates the
        entry's host. An ignored entry is not set up, so its cards stay.
        """
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
        if entry and entry.source != SOURCE_IGNORE:
            await self._async_close_cards(host)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the host or login of an existing entry, keeping its device.

        Fork change (docs/fixes.md): one form for all three, so the login can
        also be changed while the stored one still works.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host, problem = _clean_host(user_input[CONF_HOST])
            if problem:
                errors = {CONF_HOST: problem}
            else:
                self._data = self._reconfigured_data(
                    entry.data, {**user_input, CONF_HOST: host}
                )
                errors, mac = await read_device(self.hass, self._data)
                if not errors:
                    return await self._async_finish_reconfigure(mac)

        schema = probatio.Schema(
            {
                probatio.Required(CONF_HOST): str,
                probatio.Optional(CONF_USERNAME): str,
                probatio.Optional(probatio.Secret(CONF_PASSWORD)): str,
            }
        )
        # The stored password is never put in the form.
        shown = user_input if user_input is not None else entry.data
        suggested = {
            key: shown[key] for key in (CONF_HOST, CONF_USERNAME) if key in shown
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    @staticmethod
    def _reconfigured_data(
        stored: Mapping[str, Any], user_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Return the entry data that the Reconfigure form asks for.

        No user name means no login. An empty password keeps the stored one,
        but only for the stored user name.
        """
        data: dict[str, Any] = {CONF_HOST: user_input[CONF_HOST]}
        if username := user_input.get(CONF_USERNAME):
            password = user_input.get(CONF_PASSWORD)
            if not password and username == stored.get(CONF_USERNAME):
                password = stored.get(CONF_PASSWORD)
            data[CONF_USERNAME] = username
            data[CONF_PASSWORD] = password or ""
        return data

    async def _async_finish_reconfigure(self, mac: str | None) -> ConfigFlowResult:
        """Save the new details if the same device answered, then reload."""
        entry = self._get_reconfigure_entry()
        unique_id = entry.unique_id
        if mac:
            await self.async_set_unique_id(mac, raise_on_progress=False)
            if unique_id is not None:
                self._abort_if_unique_id_mismatch(reason="wrong_device")
            else:
                # Fork change: an entry from before unique IDs (docs/fixes.md).
                if not self._matches_registered_entities(entry, mac):
                    return self.async_abort(reason="wrong_device")
                other = self.hass.config_entries.async_entry_for_domain_unique_id(
                    DOMAIN, mac
                )
                if other is None:
                    unique_id = mac
                elif other.source != SOURCE_IGNORE:
                    return self.async_abort(reason="used_by_other_entry")
        # Fork change: a name the user chose is kept (docs/fixes.md).
        title = entry.title
        if title == entry.data[CONF_HOST]:
            title = self._data[CONF_HOST]
        # Fork change: a card for the new address is now stale (docs/fixes.md).
        await self._async_close_cards(self._data[CONF_HOST])
        return self.async_update_reload_and_abort(
            entry,
            unique_id=unique_id,
            title=title,
            data=self._data,
        )

    def _matches_registered_entities(self, entry: ConfigEntry, mac: str) -> bool:
        """Return False if the entry's entities belong to another device.

        Every unique ID this integration creates starts with the device's MAC. An
        entry without any entities cannot be told apart, so any device matches.
        """
        entities = er.async_entries_for_config_entry(
            er.async_get(self.hass), entry.entry_id
        )
        return not entities or any(
            entity.unique_id.upper().startswith(mac) for entity in entities
        )

    # Fork addition, adapted from darek-margas/iotawatt_ha
    # (https://github.com/darek-margas/iotawatt_ha, config_flow.py,
    # Apache License 2.0): when the IoTaWatt rejects the stored password,
    # Home Assistant asks for the new one instead of failing on every update.
    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected username or password on an existing entry."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the current username and password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {**entry.data, **user_input}
            errors, mac = await read_device(self.hass, data)
            if not errors:
                # Fork change: the new login must be for the same device.
                # An entry from before unique IDs is told apart by its entities.
                if is_other_device(entry.unique_id, mac) or (
                    entry.unique_id is None
                    and mac
                    and not self._matches_registered_entities(entry, mac)
                ):
                    return self.async_abort(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        data_schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_USERNAME,
                    default=(user_input or entry.data).get(CONF_USERNAME) or "",
                ): str,
                probatio.Required(probatio.Secret(CONF_PASSWORD)): str,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=data_schema,
            description_placeholders={CONF_HOST: entry.data[CONF_HOST]},
            errors=errors,
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""
