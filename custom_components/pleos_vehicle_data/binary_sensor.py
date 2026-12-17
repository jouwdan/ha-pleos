"""Boolean vehicle readings."""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import cast

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import PleosCoordinator
from .data import reported_age
from .entity import VehicleEntity, discover
from .models import PleosConfigEntry, Reading

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: PleosConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    def create(coordinator: PleosCoordinator, car_id: str, key: str, spec: Reading) -> ReadingBinarySensor:
        cls = DoorLockSensor if key == "door_lock" else ReadingBinarySensor
        return cls(coordinator, car_id, key, spec)

    discover(entry, async_add_entities, "binary_sensor", create)


class ReadingBinarySensor(VehicleEntity, BinarySensorEntity):
    platform_domain = "binary_sensor"
    def __init__(self, coordinator: PleosCoordinator, car_id: str, key: str, spec: Reading) -> None:
        super().__init__(coordinator, car_id, key, spec)
        self._attr_device_class = cast(BinarySensorDeviceClass | None, spec.get("device_class"))

    @property
    def is_on(self) -> bool | None:
        reading = self.reading
        value = reading["value"] if reading else None
        return value == "ON" if value is not None else None


class DoorLockSensor(ReadingBinarySensor):
    """Expire a lock indication even if the car stops reporting between polls."""

    _cancel_expiry: Callable[[], None] | None = None

    @property
    def is_on(self) -> bool | None:
        age = reported_age(self.reported_at)
        if age is None or age >= self.coordinator.options["stale_minutes"] * 60 or self.coordinator.using_last_data:
            return None
        return super().is_on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._clear_expiry)
        self._schedule_expiry()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._schedule_expiry()
        super()._handle_coordinator_update()

    @callback
    def _clear_expiry(self) -> None:
        if self._cancel_expiry:
            self._cancel_expiry()
            self._cancel_expiry = None

    @callback
    def _schedule_expiry(self) -> None:
        self._clear_expiry()
        if self.is_on is not None and (stamp := self.reported_at):
            deadline = datetime.fromisoformat(stamp) + timedelta(minutes=self.coordinator.options["stale_minutes"])
            self._cancel_expiry = async_track_point_in_utc_time(self.hass, self._expire, deadline)

    @callback
    def _expire(self, now: datetime) -> None:
        self._cancel_expiry = None
        self.async_write_ha_state()
