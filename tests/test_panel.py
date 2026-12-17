"""Sidebar registration and teardown across account reloads."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components import frontend

from custom_components.pleos_vehicle_data.panel import PATH, async_setup_panel
from support import HomeAssistantTestCase, entry


class PanelTests(HomeAssistantTestCase):
    async def test_opt_in_shared_panel_and_reload(self):
        hass = self.hass
        other = entry()
        hass.config_entries._entries[other.entry_id] = other
        hass.http = MagicMock()
        register = hass.http.async_register_static_paths = AsyncMock()
        hass.config.components.add("frontend")
        await async_setup_panel(hass, self.entry)
        register.assert_not_called()
        for account in [self.entry, other]:
            hass.config_entries.async_update_entry(account, options={"diagnostics_panel": True})
        await asyncio.gather(*(async_setup_panel(hass, account) for account in [self.entry, other]))
        self.assertTrue(hass.data[frontend.DATA_PANELS][PATH].require_admin)
        await self.entry._async_process_on_unload(hass)
        self.assertTrue(frontend.async_panel_exists(hass, PATH))
        await other._async_process_on_unload(hass)
        self.assertFalse(frontend.async_panel_exists(hass, PATH))
        await async_setup_panel(hass, self.entry)
        register.assert_awaited_once()
        self.assertTrue(frontend.async_panel_exists(hass, PATH))
        await self.entry._async_process_on_unload(hass)

    async def test_no_frontend_conflict_and_registration_error(self):
        hass = self.hass
        hass.config_entries.async_update_entry(self.entry, options={"diagnostics_panel": True})
        await async_setup_panel(hass, self.entry)
        self.assertFalse(frontend.async_panel_exists(hass, PATH))
        hass.config.components.add("frontend")
        with patch.object(frontend, "async_panel_exists", return_value=True):
            await async_setup_panel(hass, self.entry)
        hass.http = MagicMock()
        hass.http.async_register_static_paths = AsyncMock(side_effect=RuntimeError)
        await async_setup_panel(hass, self.entry)
        self.assertFalse(frontend.async_panel_exists(hass, PATH))
