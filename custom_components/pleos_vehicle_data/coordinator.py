"""Fetch each account once and share its data across all vehicle entities."""

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, cast

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .account import account_id, vehicle_ids
from pleos_client import ApiError, AuthError, PleosClient
from .archive import ResponseArchive
from .charging import ChargingSessions
from .capabilities import capabilities
from .const import (BRANDS, DEFAULT_OPTIONS, DOMAIN, ENDPOINTS, ENDPOINT_NAMES, SNAPSHOT_ENDPOINTS,
                    SNAPSHOT_POLL_MINUTES, TRIP_ENDPOINTS, TRIP_POLL_MINUTES)
from .data import (Rejections, finite_number, identifier, location, new_trips, readings, reported_age, trip_readings,
                   trip_summary, vehicle_id)
from .economy import EVEconomy, battery_energy
from .ranges import RANGE_PREFIX, TYRE_PREFIX, RangeCache
from .geocode import ReverseGeocoder
from .statistics import TripStatistics
from .trips import TripTracker
from .models import CoordinatorData, Options, Reading, Trip, VehicleState

if TYPE_CHECKING:
    from .models import PleosConfigEntry

LOGGER = logging.getLogger(__name__)

# Fields of Get Vehicles that already have named attributes or the sensor state.
NAMED_VEHICLE_FIELDS = ("vin", "nickname", "name", "sellname", "type")
# Returned by _fetch when an endpoint was not queried or failed; its diagnostic sensor says why.
SKIPPED = object()


class PleosCoordinator(DataUpdateCoordinator[CoordinatorData]):
    config_entry: PleosConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PleosConfigEntry, client: PleosClient) -> None:
        self.client = client
        self._credentials = (client.credentials["clientId"], client.credentials["clientSecret"])
        self.brand = cast(str, entry.data["brand"])
        self.account_id = account_id(entry)
        self.account_name = entry.title
        self.options = cast(Options, DEFAULT_OPTIONS | dict(entry.options))
        super().__init__(hass, LOGGER, config_entry=entry, name=BRANDS[self.brand],
                         update_interval=timedelta(minutes=SNAPSHOT_POLL_MINUTES))
        self.trips = TripTracker(hass, entry.entry_id, TRIP_POLL_MINUTES)
        self.archive = ResponseArchive(hass, entry.entry_id, self.account_id) if self.options["archive"] else None
        # Trips waiting to be fired on each car's Trip event entity: {car_id: [(event_type, attributes)]}.
        self.trip_queue: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        self.new_trips: list[tuple[str, str, Trip]] = []  # [(car_id, endpoint, trip)] found in the running poll.
        self.statistics = TripStatistics(hass, entry.entry_id)
        self.fetched_trips: list[tuple[str, str, object]] = []  # [(car_id, endpoint, data)] returned in the running poll.
        self.charging = ChargingSessions(hass, entry.entry_id)
        self.ranges = RangeCache(hass, entry.entry_id)
        self.economy = EVEconomy(hass, entry.entry_id)
        self.geocoder = ReverseGeocoder(
            client.session, self.options["geocoder_url"], self.options["geocoder_key"]
        )
        self.last_successful_poll: datetime | None = None
        self.using_last_data = False
        self._refresh_waiters: set[asyncio.Future[bool]] = set()
        self._poll_tasks: set[asyncio.Task[object]] = set()

    async def async_refresh_for_service(self) -> None:
        """Wait for the next completed poll, including a poll already in progress."""
        if self._shutdown_requested:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="refresh_cancelled")
        completed: asyncio.Future[bool] = self.hass.loop.create_future()
        self._refresh_waiters.add(completed)
        try:
            try:
                await asyncio.shield(self.config_entry.async_create_background_task(
                    self.hass, self.async_request_refresh(), "Pleos manual refresh"
                ))
            except asyncio.CancelledError:
                if self._shutdown_requested:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="refresh_cancelled"
                    ) from None
                raise
            if not await completed:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="refresh_cancelled" if self._shutdown_requested else "refresh_failed",
                )
        finally:
            self._refresh_waiters.discard(completed)

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        # HA's debouncer starts deferred polls outside the entry's task collection.
        polls = tuple(self._poll_tasks)
        for task in polls:
            task.cancel()
        await asyncio.gather(*polls, return_exceptions=True)
        for completed in self._refresh_waiters:
            if not completed.done():
                completed.set_result(False)

    async def _async_update_data(self) -> CoordinatorData:
        task = asyncio.current_task()
        assert task is not None
        self._poll_tasks.add(task)
        can_keep_data = self.last_update_success or self.using_last_data
        self.using_last_data = False
        try:
            vehicles = await self.client.vehicles()
            # An older poll must not overwrite evidence saved with a replacement key.
            entry = self.config_entry
            if self._credentials == (entry.data["client_id"], entry.data["client_secret"]):
                known = vehicle_ids(self.account_id, (vehicle["vin"] for vehicle in vehicles))
                if entry.data.get("known_vehicle_ids") != known:
                    self.hass.config_entries.async_update_entry(entry, data=dict(entry.data) | {"known_vehicle_ids": known})
            if self.options["trip_events"]:
                await self.trips.load()
            await self.trips.load_window()
            await self.trips.load_fired()
            await self.statistics.load()
            self.new_trips, self.fetched_trips = [], []
            result: CoordinatorData = {"status": "connected" if vehicles else "no_vehicles", "cars": {}}
            pending: list[tuple[str, str, Trip]] = []
            trip_cache: dict[str, VehicleState] = {}
            now = datetime.now(timezone.utc)
            if self.archive:
                await self.archive.load()
                self.archive.begin()
                self.archive.add_vehicles(now, vehicles, self.client.vehicles_metadata)
            for vehicle in vehicles:
                car_id = vehicle_id(self.account_id, vehicle["vin"])
                car = await self._update_car(car_id, vehicle, result, pending, now)
                result["cars"][car_id] = car
                if self.trips.due(car_id, now) and all(
                    car["readings"][identifier(endpoint) + "_api"]["value"] != "error" for endpoint in TRIP_ENDPOINTS
                ):
                    trip_cache[car_id] = car
            await self.ranges.apply(result["cars"])
            for car in result["cars"].values():
                car["readings"]["vehicle_capabilities"] = capabilities(car, self.options["stale_minutes"])
            await self.economy.apply(result["cars"], self.options["stale_minutes"])
            if self.options["trip_events"]:
                # Announce only after every car was read, so a failed poll cannot mark trips as seen.
                await self.trips.announce(self.brand, pending)
            if self.archive:
                await self.archive.flush()
            await self.trips.save_window()
            await self._queue_trip_events()
            await self._update_statistics(result)
            await self.charging.apply(result["cars"], self.options["stale_minutes"], self.options["charging_efficiency"])
            if result["status"] != "rate_limited":
                for car_id, car in trip_cache.items():
                    self.trips.remember(car_id, now, car)
                self.trips.cache = {car_id: cached for car_id, cached in self.trips.cache.items()
                                    if car_id in result["cars"]}
            if all(car["readings"][identifier(endpoint) + "_api"]["value"] != "error"
                   for car in result["cars"].values() for endpoint in ENDPOINTS):
                self.last_successful_poll = datetime.now(timezone.utc)
            return result
        except AuthError:
            raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="personal_key_rejected") from None
        except ApiError as error:
            self.using_last_data = bool(self.data) and can_keep_data and (
                error.status in (0, 429) or 500 <= error.status < 600
            )
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="account_refresh_failed") from None
        finally:
            self._poll_tasks.discard(task)

    @callback
    def _async_refresh_finished(self) -> None:
        super()._async_refresh_finished()
        success = self.last_update_success and all(
            car["readings"][identifier(endpoint) + "_api"]["value"] != "error"
            for car in (self.data or {}).get("cars", {}).values()
            for endpoint in ENDPOINTS
        )
        for completed in self._refresh_waiters:
            if not completed.done():
                completed.set_result(success)

    async def _update_car(
        self, car_id: str, vehicle: dict[str, Any], result: CoordinatorData,
        pending: list[tuple[str, str, Trip]], now: datetime,
    ) -> VehicleState:
        car: VehicleState = {"vehicle": vehicle, "readings": {"vehicle_information": self._vehicle_information(vehicle)},
               "sources": {}, "location": None}
        fetch_trips = self.trips.due(car_id, now)
        for endpoint in ENDPOINTS:
            source = self._diagnostic_source(endpoint, now)
            car["readings"][identifier(endpoint) + "_api"] = source
            if endpoint in TRIP_ENDPOINTS and not fetch_trips:
                self.trips.reuse(car_id, endpoint, car)
                continue
            data = await self._fetch(car_id, vehicle, endpoint, source, result, now)
            if data is SKIPPED:
                continue
            if self.archive:
                self.archive.add_response(car_id, endpoint, now, source["attributes"].get("query"),
                                          source["attributes"].get("api_metadata"), data)
            if endpoint in TRIP_ENDPOINTS:
                self._apply_trips(car_id, car, endpoint, data, source, pending)
            else:
                self._apply_snapshot(car_id, car, endpoint, data, source)
        if self.options["location"] and self.options["reverse_geocode"]:
            await self.geocoder.apply(car)
        self._add_door_lock(car)
        self._retain_measurements(car_id, car)
        if alternate := car["readings"].get("powertrains_batteries_main_remainratio"):
            alternate.pop("entity_category", None)
            primary = car["readings"].get("batteries_charge_stateofcharge")
            if primary and reported_age(primary.get("attributes", {}).get("reported_at", car["sources"].get("batteries"))) is not None:
                alternate["entity_category"] = "diagnostic"
        return car

    @staticmethod
    def _add_door_lock(car: VehicleState) -> None:
        """Only a single status snapshot can confirm all four side doors locked."""
        readings = car["readings"]
        doors = {
            f"{position}_{side}": readings.get(f"status_doors_row{row}_{side}", {}).get("value")
            for row, position in ((1, "front"), (2, "rear")) for side in ("left", "right")
        }
        if not any(doors.values()):
            return
        unconfirmed = [door for door, state in doors.items() if state != "locked"]
        # Home Assistant lock binary sensors are on when unlocked. Closed alone is ambiguous.
        value = None
        if "open" in doors.values():
            value = "ON"
        elif not unconfirmed:
            value = "OFF"
        readings["door_lock"] = {"name": "Door lock", "source": "status", "domain": "binary_sensor",
                                 "device_class": "lock", "value": value,
                                 "attributes": {"doors_not_confirmed_locked": unconfirmed}}

    def _retain_measurements(self, car_id: str, car: VehicleState) -> None:
        previous = self.data["cars"].get(car_id) if self.data else None
        for key, reading in (previous["readings"].items() if previous else ()):
            endpoint = reading["source"]
            if (endpoint not in SNAPSHOT_ENDPOINTS or endpoint == "locations" or key.startswith((RANGE_PREFIX, TYRE_PREFIX))
                    or reading["domain"] != "sensor" or not finite_number(reading["value"])
                    or (reading.get("device_class") not in ("battery", "distance", "temperature", "pressure")
                        and key != "powertrains_engine_fuellevel"
                        and not key.startswith("batteries_charge_targetstateofcharge_"))):
                continue
            source = car["readings"][identifier(endpoint) + "_api"]
            status = source["attributes"].get("http_status", -1)
            if source["value"] != "error" or not (status in (0, 429) or 500 <= status < 600):
                continue
            attrs = reading.get("attributes", {})
            stamp = attrs.get("reported_at", previous["sources"].get(endpoint) if previous else None)
            if reported_age(stamp) is not None:
                car["readings"][key] = reading | {"attributes": attrs | {
                    "reported_at": stamp, "last_known": True, "data_stale": True,
                }}

    def _vehicle_information(self, vehicle: dict[str, Any]) -> Reading:
        attributes = {"vin": vehicle["vin"], "nickname": vehicle.get("nickname"),
                      "model_code": vehicle.get("name"), "model": vehicle.get("sellname"),
                      "api_metadata": self.client.vehicles_metadata}
        # Keep every other field Get Vehicles returns, without overwriting the named ones above.
        for field, value in vehicle.items():
            if field not in NAMED_VEHICLE_FIELDS and value is not None:
                attributes.setdefault(identifier(re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(field))), value)
        return {"name": "Vehicle information", "value": vehicle.get("type") or "UNKNOWN", "domain": "sensor",
                "entity_category": "diagnostic", "source": "vehicles", "attributes": attributes}

    @staticmethod
    def _diagnostic_source(endpoint: str, now: datetime) -> Reading:
        return {"name": ENDPOINT_NAMES[endpoint] + " API", "value": "no_data", "domain": "sensor",
                "entity_category": "diagnostic", "source": endpoint, "device_class": "enum",
                "options": ["available", "no_data", "error", "disabled"],
                "attributes": {"fetched_at": now.isoformat()}}

    async def _fetch(
        self, car_id: str, vehicle: dict[str, Any], endpoint: str, source: Reading,
        result: CoordinatorData, now: datetime,
    ) -> object:
        """Query one endpoint, recording the outcome on its diagnostic sensor."""
        if endpoint == "locations" and not self.options["location"]:
            source["value"] = "disabled"
            return SKIPPED
        if result["status"] == "rate_limited":
            source["value"] = "error"
            source["attributes"] = {"http_status": 429, "error_code": "rate_limited"}
            self._log_endpoint_transition(car_id, endpoint, source)
            return SKIPPED
        date_range = self.trips.query_range(car_id, endpoint, now) if endpoint in TRIP_ENDPOINTS else None
        try:
            response = await self.client.vehicle_data(vehicle["vin"], endpoint, date_range)
        except ApiError as error:
            date_range = error.query
            if error.status == 429:
                result["status"] = "rate_limited"
            source["value"] = "no_data" if error.code == "4045" else "error"
            source["attributes"].update(http_status=error.status, error_code=error.code)
            if date_range:
                source["attributes"]["query"] = date_range
                if error.code == "4045":
                    self.trips.covered(car_id, endpoint, date_range)
            # An unsupported or failing endpoint must not hide other data.
            self._log_endpoint_transition(car_id, endpoint, source)
            return SKIPPED
        data, date_range = response.data, response.query
        if self.client.trip_max_days is not None and self.trips.max_days != self.client.trip_max_days:
            self.trips.max_days = self.client.trip_max_days
            LOGGER.info("Pleos accepted a shorter trip query; querying %s days from now on", self.trips.max_days)
        if date_range:
            source["attributes"]["query"] = date_range
            self.trips.covered(car_id, endpoint, date_range)
        source["attributes"]["api_metadata"] = response.metadata
        if isinstance(data, dict):
            source["attributes"]["data"] = data
        self._log_endpoint_transition(car_id, endpoint, source)
        return data

    def _log_endpoint_transition(self, car_id: str, endpoint: str, source: Reading) -> None:
        previous_car = self.data["cars"].get(car_id) if self.data else None
        previous: Reading = previous_car["readings"].get(identifier(endpoint) + "_api", {}) if previous_car else {}
        failed = source["value"] == "error"
        if failed and previous.get("value") != "error":
            LOGGER.warning("Pleos %s for %s is unavailable (HTTP %s, code %s)",
                           endpoint, car_id, source["attributes"].get("http_status"),
                           source["attributes"].get("error_code"))
        elif not failed and previous.get("value") == "error":
            LOGGER.info("Pleos %s for %s recovered", endpoint, car_id)

    def _apply_trips(
        self, car_id: str, car: VehicleState, endpoint: str, data: object, source: Reading,
        pending: list[tuple[str, str, Trip]],
    ) -> None:
        rejections = Rejections(endpoint)
        current, start = trip_readings(endpoint, data, rejections)
        source["field_issues"] = rejections.field_issues
        source["attributes"] |= rejections.attributes()
        if self.options["trip_events"]:
            pending.extend((car_id, endpoint, trip) for trip in self.trips.unseen(car_id, endpoint, data))
        car["sources"][endpoint] = start
        car["readings"].update({key: value | {"source": endpoint} for key, value in current.items()})
        self.new_trips.extend((car_id, endpoint, trip) for trip in self.trips.unfired(car_id, endpoint, data))
        self.fetched_trips.append((car_id, endpoint, data))
        trips = data.get("trips") if isinstance(data, dict) else None
        source["value"] = "available" if isinstance(trips, list) and trips else "no_data"
        source["attributes"]["trip_count"] = len(trips) if isinstance(trips, list) else 0

    async def _queue_trip_events(self) -> None:
        """Queue every new trip for its car's Trip event entity, oldest first, once the poll succeeded."""
        found, self.new_trips = self.new_trips, []
        order = {endpoint: index for index, endpoint in enumerate(TRIP_ENDPOINTS)}
        found.sort(key=lambda item: (datetime.fromisoformat(item[2]["triggerStartTime"].replace("Z", "+00:00")),
                                     order[item[1]]))
        for car_id, endpoint, trip in found:
            self.trip_queue.setdefault(car_id, []).append((identifier(endpoint), trip_summary(endpoint, trip)))
        await self.trips.mark_fired(found)

    async def _update_statistics(self, result: CoordinatorData) -> None:
        """Place every returned trip in its drive hour, once the poll succeeded."""
        fetched, self.fetched_trips = self.fetched_trips, []
        changed = False
        for car_id, endpoint, data in fetched:
            vehicle = result["cars"][car_id]["vehicle"]
            name = vehicle.get("nickname") or vehicle.get("sellname") or BRANDS[self.brand] + " vehicle"
            for trip in new_trips(data, set()):
                changed |= self.statistics.add(car_id, endpoint, trip, name)
        await self.statistics.flush(changed)

    def _charging_completion(self, current: dict[str, Reading], stamp: str | None) -> Reading:
        """Anchor the estimate to the battery report, never the time of polling."""
        result: Reading = {"name": "Estimated charging completion", "source": "batteries", "domain": "sensor",
                           "device_class": "timestamp", "value": None, "attributes": {"estimated": True}}
        minutes = current["batteries_charge_remaintime"]["value"]
        age = reported_age(stamp)
        if (stamp and age is not None and finite_number(minutes) and minutes > 0
                and age < min(minutes, self.options["stale_minutes"]) * 60
                and current.get("batteries_charge_charging", {}).get("value") == "ON"
                and current.get("batteries_charge_status", {}).get("value") in
                ("charging", "fast_charging", "wireless_charging")):
            result["value"] = (datetime.fromisoformat(stamp) + timedelta(minutes=minutes)).isoformat()
        return result

    def _apply_snapshot(
        self, car_id: str, car: VehicleState, endpoint: str, data: object, source: Reading,
    ) -> None:
        raw_stamp = data.get("timestamp") if isinstance(data, dict) else None
        stamp = raw_stamp if isinstance(raw_stamp, str) else None
        car["sources"][endpoint] = stamp
        rejections = Rejections(endpoint)
        current = readings(endpoint, data, car["vehicle"].get("type"), rejections)
        if (endpoint == "batteries" and car["vehicle"].get("type") == "EV"
                and "batteries_charge_stateofcharge" in current
                and isinstance(data, dict) and isinstance(charge := data.get("charge"), dict)
                and charge.get("batteryCapacity") is None):
            capacity = self.options["battery_capacity_kwh"].get(car_id)
            if finite_number(capacity) and 0 < capacity <= 1000:
                current["batteries_charge_batterycapacity"] = {
                    "name": "Battery capacity", "domain": "sensor", "device_class": "energy_storage",
                    "unit_of_measurement": "kWh", "value": capacity, "attributes": {"capacity_source": "configured"},
                }
        odometer = current.get("driving_odometer")
        if (odometer and car_id in self.options["odometer_km_vehicles"]
                and odometer["unit_of_measurement"] == "mi"):
            # Correct a confirmed API unit-label error without changing the raw response.
            odometer["unit_of_measurement"] = "km"
            odometer.setdefault("attributes", {})["api_unit_of_measurement"] = "mi"
        if endpoint == "batteries" and car["vehicle"].get("type") == "EV":
            current.update(battery_energy(current))
        source["field_issues"] = rejections.field_issues
        source["attributes"] |= rejections.attributes()
        car["readings"].update({key: value | {"source": endpoint} for key, value in current.items()})
        source["value"] = "available" if current else "no_data"
        if endpoint == "locations":
            car["location"] = location(data)
        if endpoint == "batteries" and "batteries_charge_remaintime" in current:
            car["readings"]["estimated_charging_completion"] = self._charging_completion(current, stamp)
        age = reported_age(stamp)
        if age is None:
            return
        prefix = identifier(endpoint)
        for suffix, name, reading in (
            ("reported_at", " last reported", Reading(value=stamp, device_class="timestamp")),
            ("data_age", " data age", Reading(value=round(age / 60, 1), unit_of_measurement="min")),
        ):
            car["readings"][prefix + "_" + suffix] = reading | {
                "name": ENDPOINT_NAMES[endpoint] + name, "domain": "sensor", "source": endpoint,
                "entity_category": "diagnostic",
            }
