"""Describe field availability without publishing vehicle data or inferring hardware support."""

from .const import ENDPOINT_NAMES, ENDPOINTS, SNAPSHOT_ENDPOINTS, TRIP_ENDPOINTS
from .data import NAMES, TRIP_FIELDS, TRIP_NAMES, identifier, reported_age
from .models import Reading, VehicleState

# Use only the documented field catalog. Warning flags are derived from one list.
FIELDS = {
    endpoint: {key: name for key, name in NAMES.items()
               if key.startswith(endpoint + "_") and not key.startswith("status_warning_")}
    for endpoint in SNAPSHOT_ENDPOINTS
}
for endpoint in TRIP_ENDPOINTS:
    FIELDS[endpoint] = {identifier(endpoint + "." + field): TRIP_NAMES[field] for field in TRIP_FIELDS[endpoint]}


def capabilities(car: VehicleState, stale_minutes: float) -> Reading:
    """Count reported fields, keeping source freshness and cached readings separate."""
    readings = car["readings"]
    fields: dict[str, dict[str, str]] = {}
    sources: dict[str, str] = {}
    retained = []
    configured = {}
    reported = 0
    for endpoint in ENDPOINTS:
        label = ENDPOINT_NAMES[endpoint]
        source = readings[identifier(endpoint) + "_api"]
        status = str(source["value"])
        sources[label] = status
        if status == "available" and endpoint in SNAPSHOT_ENDPOINTS:
            age = reported_age(car["sources"].get(endpoint))
            if age is None:
                sources[label] = "invalid_timestamp"
            elif age > stale_minutes * 60:
                sources[label] = "stale"
        fields[label] = {}
        for key, name in FIELDS[endpoint].items():
            reading = readings.get(key)
            if reading and reading.get("attributes", {}).get("last_known"):
                retained.append(f"{label}: {name}")
                reading = None
            issue = source.get("field_issues", {}).get(key)
            if reading and reading.get("attributes", {}).get("capacity_source") == "configured":
                configured[f"{label}: {name}"] = issue or "missing"
                state = "configured"
            elif reading:
                state = "reported" if reading["value"] is not None else "suppressed"
            else:
                state = issue or ("missing" if status == "available" else status)
            fields[label][name] = state
            reported += state == "reported"
    return {"name": "Vehicle capabilities", "domain": "sensor", "entity_category": "diagnostic",
            "source": "vehicles", "value": reported, "historical": True,
            "attributes": {"capabilities": fields, "endpoint_status": sources,
                           "configured_inputs": configured, "retained_fields": retained}}
