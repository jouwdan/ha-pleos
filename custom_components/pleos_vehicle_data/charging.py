"""Per-vehicle charging sessions from observed increases in battery charge."""

from datetime import datetime
import logging
from typing import Any, NotRequired, TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .data import finite_number, reported_age
from .models import Reading, VehicleState

LOGGER = logging.getLogger(__name__)
SESSION_EVENT = DOMAIN + "_charging_session_completed"
CHARGE_NAMES = {
    "estimated_battery_charging_power": "Estimated battery charging power",
    "estimated_charger_input_power": "Estimated charger input power",
    "current_charging_session_energy": "Current charging session energy",
    "last_charging_session_energy": "Last charging session energy",
    "total_battery_energy_charged": "Total battery energy charged",
    "total_estimated_charging_input": "Total estimated charging input",
}


class Sample(TypedDict):
    at: str
    soc: float
    capacity: float
    plugged: bool
    charging: bool
    odometer: float | None
    completion: NotRequired[str]
    target: NotRequired[float]


class Session(TypedDict):
    started_at: str
    start_soc: float
    peak_soc: float
    efficiency: float


class Ledger(TypedDict):
    sample: Sample
    active: Session | None
    completed: dict[str, Any] | None
    battery: float
    input_energy: float
    completion: NotRequired[str]
    target: NotRequired[float]
    interval_start: NotRequired[str]
    interval_kwh: NotRequired[float]


def charging_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Ledger]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.charging")


def snapshot(car: VehicleState, stale_minutes: float) -> Sample | None:
    """Never use retained percentages or a different endpoint's plug state."""
    stamp = car["sources"].get("batteries")
    age = reported_age(stamp)
    readings = car["readings"]
    level = readings.get("batteries_charge_stateofcharge", {})
    soc = level.get("value")
    capacity = readings.get("batteries_charge_batterycapacity", {}).get("value")
    plug = readings.get("batteries_charge_plugin", {}).get("value")
    charging = readings.get("batteries_charge_charging", {}).get("value")
    status = readings.get("batteries_charge_status", {}).get("value")
    if (not stamp or age is None or age > stale_minutes * 60 or level.get("attributes", {}).get("last_known")
            or not finite_number(soc) or not finite_number(capacity) or not 0 < capacity <= 1000
            or plug not in ("ON", "OFF")):
        return None
    active = charging == "ON" and plug == "ON" and status in ("charging", "fast_charging", "wireless_charging")
    if not active and not (charging == "OFF" and status in ("not_charging", "reserved_charging")):
        return None
    distance = readings.get("driving_odometer", {})
    odometer = distance.get("value")
    matched = car["sources"].get("driving") == stamp and not distance.get("attributes", {}).get("last_known")
    sample = Sample(at=stamp, soc=soc, capacity=capacity, plugged=plug == "ON", charging=active,
                    odometer=odometer if matched and finite_number(odometer) else None)
    if active:
        estimate = readings.get("estimated_charging_completion", {}).get("value")
        if isinstance(estimate, str):
            sample["completion"] = estimate
        limit = "quick" if status == "fast_charging" else "standard"
        target = readings.get("batteries_charge_targetstateofcharge_" + limit, {})
        value = target.get("value")
        if finite_number(value) and 0 < value <= 100 and not target.get("attributes", {}).get("last_known"):
            sample["target"] = value
    return sample


def summary(session: Session, sample: Sample, end: str | None = None) -> dict[str, Any]:
    energy = (session["peak_soc"] - session["start_soc"]) * sample["capacity"] / 100
    duration = datetime.fromisoformat(end or sample["at"]) - datetime.fromisoformat(session["started_at"])
    hours = duration.total_seconds() / 3600
    average = energy / hours if hours > 0 and energy > 0 else None
    return {**session, "average_battery_power_kw": round(average, 2) if average else None,
            "average_input_power_kw": round(average * 100 / session["efficiency"], 2) if average else None,
            "end_soc": sample["soc"], "reported_at": sample["at"],
            "duration_s": int(duration.total_seconds()), "battery_capacity_kwh": sample["capacity"],
            "battery_energy_kwh": round(energy, 6), "input_energy_kwh": round(energy * 100 / session["efficiency"], 6)}


def _estimated_end(previous: Ledger, sample: Sample) -> str | None:
    """Bound a confirmed finish by the last active report and the first idle one."""
    last = previous["sample"]
    estimate = previous.get("completion")
    target = previous.get("target", 100)
    if (not isinstance(estimate, str) or reported_age(estimate) is None or not finite_number(target)
            or not last["soc"] < target == sample["soc"] <= 100):
        return None
    if datetime.fromisoformat(last["at"]) < datetime.fromisoformat(estimate) < datetime.fromisoformat(sample["at"]):
        return estimate
    return None


def advance(previous: Ledger | None, sample: Sample, efficiency: float) -> Ledger:
    """Count only new percentage highs, with a fixed efficiency for each session."""
    if previous is None:
        previous = Ledger(sample=sample, active=None, completed=None, battery=0, input_energy=0)
    elif datetime.fromisoformat(sample["at"]) <= datetime.fromisoformat(previous["sample"]["at"]):
        return previous
    last = previous["sample"]
    gap = (datetime.fromisoformat(sample["at"]) - datetime.fromisoformat(last["at"])).total_seconds()
    result = previous.copy()
    result.pop("completion", None)
    result.pop("target", None)
    result.pop("interval_start", None)
    result.pop("interval_kwh", None)
    result["sample"] = sample
    session = previous["active"]
    moved = last["odometer"] is not None and sample["odometer"] is not None and last["odometer"] != sample["odometer"]
    continuous = not moved and last["capacity"] == sample["capacity"] and gap <= 24 * 3600
    if not continuous:
        # Preserve only what was observed before a drive, long gap or capacity change.
        if session is not None:
            result["completed"] = summary(session, last) | {
                "ended_at": last["at"], "ended_at_estimated": False, "interrupted": True,
            }
        session = None
    if session is None and sample["charging"]:
        # A recent plugged-in baseline captures the gain before the first active report.
        start = last if continuous and last["plugged"] and gap <= 3600 and last["soc"] < sample["soc"] else sample
        session = Session(started_at=start["at"], start_soc=start["soc"], peak_soc=start["soc"], efficiency=efficiency)
    if session is not None:
        if sample["soc"] > session["peak_soc"]:
            gain = (sample["soc"] - session["peak_soc"]) * sample["capacity"] / 100
            # Exclude waiting before a charge, recovery after a dip and the final idle interval.
            if (last["charging"] and sample["charging"] and last["soc"] == session["peak_soc"]
                    and 60 <= gap <= 3600):
                result["interval_start"] = last["at"]
                result["interval_kwh"] = gain
            result["battery"] += gain
            result["input_energy"] += gain * 100 / session["efficiency"]
            session = session.copy()
            session["peak_soc"] = sample["soc"]
        if sample["charging"]:
            # An updated target invalidates a forecast for the previous limit.
            target = sample.get("target", previous.get("target", 100) if continuous else 100)
            estimate = sample.get("completion")
            if continuous and target == previous.get("target"):
                estimate = estimate or previous.get("completion")
            if estimate:
                result["completion"] = estimate
                result["target"] = target
        else:
            end = _estimated_end(previous, sample)
            result["completed"] = summary(session, sample, end) | {
                "ended_at": end or sample["at"], "ended_at_estimated": end is not None, "interrupted": False,
            }
            session = None
    result["active"] = session
    return result


def publish_power(car: VehicleState, ledger: Ledger, fresh: bool) -> None:
    """Report the last observed interval, never infer instant power from one percentage."""
    sample, active = ledger["sample"], ledger["active"]
    attrs: dict[str, Any] = {"estimated": True, "reported_at": sample["at"]}
    battery = charger = None
    if fresh and not active:
        battery = charger = 0.0
    elif fresh and active:
        attrs["efficiency"] = active["efficiency"]
        start, gain = ledger.get("interval_start"), ledger.get("interval_kwh")
        if isinstance(start, str) and reported_age(start) is not None and finite_number(gain) and gain > 0:
            seconds = (datetime.fromisoformat(sample["at"]) - datetime.fromisoformat(start)).total_seconds()
            if 60 <= seconds <= 3600:
                battery = gain * 3600 / seconds
                charger = battery * 100 / active["efficiency"]
                attrs.update(interval_start=start, interval_seconds=round(seconds, 3))
    for key, power in (("estimated_battery_charging_power", battery), ("estimated_charger_input_power", charger)):
        car["readings"][key] = {
            "name": CHARGE_NAMES[key], "domain": "sensor", "source": "batteries",
            "device_class": "power", "unit_of_measurement": "kW", "state_class": "measurement",
            "value": round(power, 2) if power is not None else None, "attributes": attrs.copy(),
        }


def publish(car: VehicleState, ledger: Ledger, fresh: bool) -> None:
    publish_power(car, ledger, fresh)
    active, completed = ledger["active"], ledger["completed"]
    sample = ledger["sample"]
    current = summary(active, sample) if active else {}
    common = {"estimated": True, "reported_at": sample["at"]}
    for key, value, attributes in (
        ("current_charging_session_energy", current.get("battery_energy_kwh", 0) if fresh else None,
         {"active": bool(active) if fresh else None} | current),
        ("last_charging_session_energy", completed.get("battery_energy_kwh") if completed else None, completed or {}),
        ("total_battery_energy_charged", round(ledger["battery"], 6), {}),
        ("total_estimated_charging_input", round(ledger["input_energy"], 6), {}),
    ):
        reading: Reading = {"name": CHARGE_NAMES[key], "domain": "sensor", "source": "batteries",
                            "device_class": "energy", "unit_of_measurement": "kWh", "value": value,
                            "attributes": common | attributes, "historical": key != "current_charging_session_energy"}
        if key.startswith("total_"):
            reading["state_class"] = "total_increasing"
        car["readings"][key] = reading


def valid_ledger(row: Ledger) -> bool:
    """Reject malformed checkpoints rather than resetting a cumulative meter."""
    sample, session, completed = row["sample"], row["active"], row["completed"]
    return (reported_age(sample["at"]) is not None and finite_number(sample["soc"]) and 0 <= sample["soc"] <= 100
            and finite_number(sample["capacity"]) and 0 < sample["capacity"] <= 1000
            and (sample["odometer"] is None or finite_number(sample["odometer"]))
            and isinstance(sample["plugged"], bool) and sample["charging"] is (session is not None)
            and all(finite_number(v) and v >= 0 for v in (row["battery"], row["input_energy"]))
            and (session is None or (reported_age(session["started_at"]) is not None
                 and all(finite_number(session.get(k)) for k in ("start_soc", "peak_soc", "efficiency"))
                 and 0 <= session["start_soc"] <= session["peak_soc"] <= 100 and 0 < session["efficiency"] <= 100))
            and (completed is None or (isinstance(completed, dict) and finite_number(completed["battery_energy_kwh"]))))


class ChargingSessions:
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.hass, self.entry_id = hass, entry_id
        self.store = charging_store(hass, entry_id)
        self.saved: dict[str, Ledger] | None = None

    async def apply(self, cars: dict[str, VehicleState], stale_minutes: float, efficiency: float) -> None:
        if self.saved is None:
            try:
                data = await self.store.async_load()
                if data is not None and (not isinstance(data, dict) or not all(valid_ledger(v) for v in data.values())):
                    raise ValueError("Invalid checkpoint")
                self.saved = data or {}
            except (HomeAssistantError, OSError, ValueError, KeyError, TypeError):
                LOGGER.warning("Could not load charging sessions; leaving stored totals untouched")
                return
        if not finite_number(efficiency) or not 1 <= efficiency <= 100:
            LOGGER.warning("Invalid charging efficiency; leaving stored totals untouched")
            return
        updated = self.saved.copy()
        samples: dict[str, Sample | None] = {}
        events = {}
        for car_id, car in cars.items():
            if car["vehicle"].get("type") != "EV":
                continue
            old = self.saved.get(car_id)
            sample = samples[car_id] = snapshot(car, stale_minutes)
            if sample:
                updated[car_id] = advance(old, sample, efficiency)
                completed = updated[car_id]["completed"]
                if completed and old and completed != old["completed"]:
                    events[car_id] = completed
        if updated != self.saved:
            try:
                await self.store.async_save(updated)
            except (HomeAssistantError, OSError):
                LOGGER.warning("Could not save charging sessions; keeping the previous checkpoint")
                return
            self.saved = updated
        for car_id, sample in samples.items():
            if ledger := updated.get(car_id):
                publish(cars[car_id], ledger, sample == ledger["sample"])
        for car_id, event in events.items():
            device = dr.async_get(self.hass).async_get_device_by_identifier((DOMAIN, car_id), self.entry_id)
            self.hass.bus.async_fire(SESSION_EVENT, event | {"vehicle_id": car_id, "device_id": device.id if device else None})
