"""Optional Home Assistant sidebar for the existing capability sensors."""

import asyncio
import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .models import PleosConfigEntry

PATH = "pleos-diagnostics"
MODULE = "/pleos_vehicle_data/diagnostics.js"
_LOCK = HassKey[asyncio.Lock]("pleos_vehicle_data.panel_lock")
_USERS = HassKey[set[str]]("pleos_vehicle_data.panel_entries")
_LOGGER = logging.getLogger(__name__)


async def async_setup_panel(hass: HomeAssistant, entry: PleosConfigEntry) -> None:
    """Share one static route and panel across accounts, including options reloads."""
    if not entry.options.get("diagnostics_panel") or "frontend" not in hass.config.components:
        return
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        if not hass.data.get(_USERS):
            if frontend.async_panel_exists(hass, PATH):
                _LOGGER.warning("Cannot register Pleos Diagnostics because /%s is already in use", PATH)
                return
            try:
                if _USERS not in hass.data:
                    await hass.http.async_register_static_paths([
                        StaticPathConfig(MODULE, str(Path(__file__).with_name("diagnostics.js")), False)
                    ])
                    hass.data[_USERS] = set()
                await panel_custom.async_register_panel(
                    hass, PATH, "pleos-diagnostics-panel", sidebar_title="Pleos Diagnostics",
                    sidebar_icon="mdi:car-info", module_url=MODULE, require_admin=True,
                )
            except (OSError, RuntimeError, ValueError):
                _LOGGER.exception("Could not load the optional Pleos Diagnostics panel")
                return
        users = hass.data[_USERS]
        users.add(entry.entry_id)

        @callback
        def remove_panel() -> None:
            users.discard(entry.entry_id)
            if not users:
                frontend.async_remove_panel(hass, PATH)

        entry.async_on_unload(remove_panel)
