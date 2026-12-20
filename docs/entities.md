# Entities and vehicle data

[Back to setup guide](../README.md)

## Entities and devices

Each account entry creates an **API device** (for example *Kia API* or *Kia 2 API*) and one device per car.

| Device | Entity | What it shows |
| --- | --- | --- |
| API device | **Connection** | `connected`, `no_vehicles` (the key works but grants no car; see [No vehicles](troubleshooting.md#no-vehicles)), `key_required` (replace the personal key), `api_unavailable` (Pleos could not be reached) or `rate_limited` (Pleos asked to slow down; requests pause until it allows them again) |
| API device | **Archive** | Only when the archive is enabled: `ok` or `error`, with the folder, last write and last error |
| API device | **Last successful poll** | When Home Assistant last completed this account's poll without request errors. This is the fetch completion time, not when the car uploaded its data. |
| Car | Readings | Supported sensors and binary sensors when the API supplies valid values, for example **Battery level**, **Odometer**, **Front left door** |
| Car | **(last trip)** sensors | The latest trip's final sample per trip field, with [trip summaries](trips.md#trip-readings) |
| Car | **Trip** | Event entity firing once per trip; see [Trip event entity](trips.md#trip-event-entity) |
| Car | **Location** | GPS tracker, when location is enabled and the car reports valid WGS84 coordinates |
| Car | **Vehicle information** | Diagnostic: powertrain type, with VIN, model and every other Get Vehicles field as attributes |
| Car | ***Endpoint* API** | Diagnostic, one per endpoint: `available`, `no_data`, `error` or `disabled`, with the raw response, query and rejected values (see [API coverage](#api-coverage)) |
| Car | ***Endpoint* last reported**, ***Endpoint* data age** | Diagnostic, per status endpoint: when the car last reported that data and how old it is |

**Last successful poll** advances only when the vehicle list and all endpoints requested in that poll finish without errors. Disabled endpoints, trip data reused between scheduled trip polls, and an API `no_data` result do not count as failures. Authentication, connection, rate-limit and individual endpoint errors leave the timestamp unchanged. It remains visible during failures and starts unknown after setup/reload until a poll succeeds. Check each car's **last reported** and **data age** sensors for the age of the actual vehicle readings; a successful poll can return old data.

## Vehicle capabilities

Open **Settings → Devices & services → Pleos Vehicle Data → Devices → your vehicle → Diagnostic → Vehicle capabilities**. The sensor counts documented fields with a `reported` status in the latest responses. Its `capabilities` attribute groups field names by endpoint. Trip fields describe the final sample of the most recent trip for that endpoint, including results reused between trip polls. The warnings list counts once. Derived estimates and duplicate numbered ranges do not increase the count.

| Field status | Meaning |
| --- | --- |
| `reported` | Pleos supplied a value the integration accepted, including zero or false. |
| `configured` | A configured value fills the gap. Check `configured_inputs` for the original field status. |
| `missing` | The endpoint supplied other readings but this field was absent. |
| `null` or `invalid` | Pleos explicitly supplied an empty value or marked it invalid. |
| `rejected` | The parser rejected the field. Check the corresponding API diagnostic sensor for example reasons. |
| `suppressed` | The integration intentionally hides the value, for example a charge duration after unplugging. |
| `no_data`, `disabled` or `error` | The endpoint had no usable readings, was disabled or failed. |

Check `endpoint_status` for stale snapshots or invalid timestamps. A field can be reported even when the snapshot is old. The `retained_fields` list identifies readings kept from earlier reports. They do not count as newly reported.

This describes observations from the latest poll. Missing data alone cannot establish which features the vehicle supports. No extra requests are made. The report contains labels, statuses, counts and warning report time and is included in the existing vehicle and entry diagnostics under `readings.vehicle_capabilities`. The rest of the diagnostics download can contain additional data. The detailed report is excluded from recorder history.

### Vehicle warnings

The `vehicle_warnings` attribute lists each applicable warning as `active`, `inactive` or `unknown`. Active means the latest valid vehicle status list included the warning. Inactive means the list omitted it. Missing or malformed lists and invalid timestamps give unknown states. Check `warnings_reported_at` and the Vehicle status entry in `endpoint_status` for freshness. A stale report describes a previous observation.

The general tyre warning and each wheel warning come from this list independently of the numerical pressures. An inactive warning cannot confirm correct inflation. The list counts once toward field availability. Additional codes without a matching warning sensor contribute to `unmapped_warning_count` without publishing their contents.

### Pleos Diagnostics panel

In **Settings → Devices & services → Pleos Vehicle Data → Configure → Diagnostics**, enable **Show Pleos Diagnostics in the sidebar** and save. Administrators can then open **Pleos Diagnostics** at `/pleos-diagnostics`. This optional panel uses Home Assistant's frontend and the Vehicle capabilities sensors. It needs no dashboard edits, external resources or additional Pleos requests.

Check **Vehicle Warnings** beneath the totals to see active warnings first, the local report time and freshness. Search for a wheel or warning name to narrow the list. The field status filter affects only **Field availability**, so it cannot hide an active warning.

Choose a vehicle, search by endpoint or field, and filter by status. Select an endpoint heading to collapse or expand it. The summary always covers the entire report. The search and status filters apply to the rows below it. Green indicates accepted data, blue a configured input, yellow missing or empty data, orange a stale endpoint, red an error or invalid input, and grey disabled or suppressed data. For configured inputs the original field status appears beneath the label.

The panel lists vehicles from all Pleos accounts. Keep their Vehicle capabilities sensors enabled. Disable the sidebar option on every account to remove the panel. Existing dashboards and sensors are unaffected.

## Supported entities and defaults

New entities are limited to the documented snapshot and trip fields listed below, plus numbered range readings when the API returns more than one range of the same kind. Their names use translation keys. Existing entities from undocumented fields retain their IDs and user settings, with a translated legacy label when no custom name is set; new undocumented fields remain available in diagnostics and optional raw archives without creating entities automatically.

New **endpoint API**, **last reported**, **data age**, **coordinate system**, trip-unit diagnostics and **Last successful poll** entities are disabled by default. Enable the ones you need in **Settings → Devices & services → Entities**. Connection, Vehicle information and Archive remain enabled. Upgrades preserve existing enabled/disabled choices, names, units and entity IDs.

## Native entity types

| Readings | Home Assistant representation |
| --- | --- |
| Actual charge percentages | `battery` measurement sensors, % |
| AC/DC charge limits; fuel level | Percentage sensors; target icons for charge limits and fuel-pump icon for fuel |
| Plug connection; charging | `plug` and `battery_charging` binary sensors |
| Bonnet, boot; sunroof | `opening` and `window` binary sensors |
| Ignition and ignition/accessory power | `power` binary sensors |
| Climate/freezer operation | `running` binary sensors |
| Sleep mode, in park, defrost, steering-wheel heating | On/off binary sensors with matching icons |
| Doors, seat levels, climate mode, fan level, charging status | Enum sensors preserving the documented states |
| Key battery warning | `battery` binary sensor: Low / Normal |
| Other individual warnings | `problem` binary sensors; fuel and engine-oil warning entities omitted for pure EVs |
| Ambient, freezer and oil temperatures; cabin target temperature | `temperature` sensors; the cabin target is a setting, not a measurement |
| Tyre pressures; battery voltage | `pressure` and `voltage` sensors with validated units |
| Odometer | `distance` sensor with `total` state class for lifetime mileage |
| Remaining ranges; altitude | `distance` sensors; ranges are estimates |
| Speed and wheel speeds | `speed` sensors |
| Charge time remaining; trip duration | `duration` sensors |
| GPS location; latitude/longitude; heading | GPS tracker; degree-valued coordinates; angle measurement for heading |
| Coordinate system; trip speed/pressure unit | Diagnostic enums |
| Trip ignition, doors and low-fuel warning | Historical `power`, `door` and `problem` binary sensors |
| Trip gear, belts, ISLA and light settings | Historical enums |
| RPM, acceleration, steering angle and angular rates | Numeric sensors with their documented units; HA has no matching device class for these units |
| Battery capacity | `energy_storage` sensor in kWh, converted from the API’s kJ value |
| Estimated EV consumption | `energy_distance` measurement sensor; kWh/100 km or mi/kWh by default |
| API connection/endpoint/archive status; reporting times | Diagnostic enums and timestamp sensors |
| Vehicle information; data age | Diagnostic text/attributes and minutes |
| Undocumented fields | Plain readings until their meaning and units are documented |

These remain read-only entities. The API does not support operating locks, windows, heating or fans, so they are not exposed as controllable switches, covers, locks, fans or climate entities.

**Battery level** is the primary charge percentage. When it has a valid reported timestamp, the separate **Traction battery level** reading from the powertrain endpoint appears under **Diagnostics**. If Battery level is missing or invalid, Traction battery level returns to the main sensor section. Both keep their own values, source timestamps, entity IDs and history; neither is a 12 V battery reading. Retained readings still follow the freshness rules below.

**Charge time remaining** is unknown while the same battery report says the plug is disconnected, because Pleos keeps sending the last estimate after unplugging. The reported minutes stay available in its `raw_value` attribute. Without a valid plug state the estimate is shown as reported.

**Estimated charging completion** adds the remaining minutes to the vehicle's battery report timestamp. Home Assistant displays the result in local time. Repeated polls of the same report keep the same finish time. The sensor requires a positive duration, an active charging flag and a matching charging, fast charging or wireless charging status. It stays unknown when the car is waiting for a scheduled charge, disconnected or sending conflicting data. It clears when the estimate passes or the report reaches the stale-data threshold, whichever comes first. Use the charging state to confirm that charging actually stopped.

Pure EVs do not get **Low fuel warning** or **Engine oil warning** entities. Hybrid, combustion and unknown vehicle types keep them; **Brake fluid warning** remains relevant to EVs. The **Warnings** sensor and raw API diagnostics always preserve the complete reported warning list, including unexpected codes. **Key battery warning** displays Low when reported and Normal when absent from a valid list; missing or invalid warning data is unknown, and a failed status request makes current warning entities unavailable.

## Door lock

**Door lock** is a read-only summary of the four side doors in one vehicle status report. Home Assistant displays **Locked** (`off`) only if all four report `locked`. Any `open` door gives **Unlocked** (`on`). Otherwise a `closed`, missing or invalid door leaves the state **Unknown** because a closed door does not confirm the lock position.

The `doors_not_confirmed_locked` attribute lists positions such as `front_left` for that report. Check `reported_at` for the observation time. The sensor becomes unknown at the configured stale-data threshold, even between polls. A failed status request can make it unavailable. The boot, bonnet and windows have separate readings. Pleos uploads can be delayed, so use the sensor for reminders and verify the vehicle directly when security matters.

## Optional address sensor

Enable **Reverse geocode vehicle location** and configure a Nominatim-compatible service under the account's options to add an **Address** sensor. GPS/location must also be enabled. This sends rounded vehicle coordinates to your chosen provider; it is off by default and has no default provider.

The sensor uses the location report's timestamp and freshness. Lookup failures produce an unknown address with a `geocoding_status` attribute; missing or invalid location timestamps also make it unknown. Failed Pleos location requests make it unavailable. Addresses longer than Home Assistant's 255-character state limit are shortened in the state, with the complete text in `full_address`. Provider attribution is shown when returned. Addresses, the configured URL and API keys are redacted from downloaded diagnostics. Address history can still be recorded locally by Home Assistant.

## Estimated battery energy

For a pure EV with battery capacity and charge level in the same report, **Remaining battery energy** estimates the energy stored in the battery. **Energy to AC charge limit** and **Energy to DC charge limit** use the corresponding limits from that report, even while parked. Each estimate is zero at or above its limit. A missing limit only affects its own sensor. Retained readings from earlier reports are excluded.

For example, at 67% with a 64.8 kWh battery, the estimated remaining energy is 43.42 kWh. Reaching an 80% AC limit takes another 8.42 kWh, while a 100% DC limit takes 21.38 kWh. These estimates assume charge percentage scales linearly with usable capacity. They exclude charging losses and should not be summed as metered electricity consumption.

## Estimated EV consumption

Pure electric vehicles (`EV`) gain **Estimated EV consumption** once matching battery and odometer reports are available. If Pleos reports a charge level but omits capacity or returns `null`, open **Settings → Devices & services → Pleos Vehicle Data → Configure → Freshness and privacy → EV battery capacity fallback**. Enter the usable capacity in kWh for the matching EV. Leave it blank or set it to 0 to disable. The **Battery capacity** sensor shows `capacity_source: configured` while using this value. A reported capacity takes precedence. Invalid readings still follow the normal validation rules. Raw responses are unchanged. Home Assistant defaults to **mi/kWh** when its distance unit is miles, otherwise **kWh/100 km**. The sensor’s settings can override this with **Wh/km**, **km/kWh**, **mi/kWh** or **kWh/100 km**; values convert along with the unit.

The estimate is cumulative across valid observed driving periods since installation. Each period uses the drop in battery percentage, battery capacity and distance travelled. The sensor divides the **total estimated energy** by the **total observed distance**, rather than averaging individual trip or polling ratios:

`kWh/100 km = total estimated energy (kWh) ÷ total observed distance (km) × 100`

For example, a 71.2 kWh battery dropping from 80% to 70% over 50 km contributes **7.12 kWh**, giving **14.24 kWh/100 km**. After charging, another 5-point drop over 20 km contributes **3.56 kWh**. The cumulative estimate becomes **15.26 kWh/100 km** over 70 km. Each period uses the capacity available at the time. The **Battery capacity** sensor converts the API value from kJ to kWh: a PV5 Passenger report of `256320` becomes `71.2 kWh`. Raw diagnostics and archives retain the original number.

To reduce percentage-rounding noise, each continuous period must cover at least **10 km and a 5-percentage-point drop** before it contributes. The first estimate stays **unknown** until a period meets both minimums. A qualifying period can continue across several drives and parked reports. Further valid observations extend that period without counting its earlier contribution again. Short periods that end before meeting the minimums are excluded.

Only battery and odometer reports with the **same vehicle timestamp** are paired. The car must report disconnected, not charging, with valid capacity, battery level and odometer. New reports older than the configured stale-data threshold are excluded. Missing, mismatched or retained inputs end the active period. Charging/plug connection, V2L/V2X or unknown charging status also ends it. A battery-level increase, capacity change, odometer decrease or impossible jump, battery loss without distance, or a gap of more than 24 hours between matching reports starts a new period. These boundaries preserve the accumulated totals; they never include energy added by charging or invent consumption for the gap.

While charging, data is missing, or a new period is below the minimums, the previous cumulative estimate stays visible with its original reporting time and `last_known: true`, `data_stale: true`. It describes accumulated historical observations, so a missing current input does not invalidate the total. An unchanged parked report can keep the estimate with the normal data-age attributes. Duplicate and out-of-order reports do not add usage. A failed account request makes the entity unavailable without deleting its totals or counting checkpoints.

Attributes include `aggregation: since_installation`, `estimated: true`, the cumulative `distance_km`, `energy_used_kwh` and `state_of_charge_drop`, and `reported_at` for the last contributing report. `window_started_at` is the start of the first contributing period; `battery_capacity_kwh` is the capacity used for the latest period. The cumulative percentage-point drop can exceed 100 across charging cycles. Totals and the current observation period survive reloads, restarts and credential replacement, with separate storage for each account and car. Removing the vehicle or integration entry clears its calculation.

**Existing installations:** upgrading to 0.11.0 uses the previously saved completed period as the starting contribution. Older versions discarded earlier periods, so the integration cannot reconstruct consumption back to the original installation date. `window_started_at` shows the actual start of the data included. Recorded sensor history is not rewritten.

This remains an estimate of **observed** usage, not an energy meter or a complete record of every drive. Battery ageing and usable versus reported capacity, rounded percentages, heating while parked, and charging or V2L missed between reports can affect it. It does not measure charger energy, charging losses or regenerated energy. Fuel/hybrid economy is not calculated.

## Charging sessions

Pure EVs with a valid capacity, battery percentage, plug state and charging status can track observed charging sessions. Tracking starts with the first valid report after installation. Historical trips and earlier charges are excluded.

| Sensor | Value in kWh |
| --- | --- |
| **Current charging session energy** | Estimated battery gain so far. Zero while idle and unknown without a usable current report. |
| **Last charging session energy** | Battery gain in the most recently finished session. Unknown until one finishes. |
| **Total battery energy charged** | Cumulative observed battery gain across sessions, including the current one. |
| **Total estimated charging input** | Cumulative battery gain divided by the efficiency in effect for each session. |

Both totals use the `total_increasing` state class. They cover **all charging locations**, including public chargers. They describe the same charging activity from two perspectives. Adding them together or adding either one to an existing charger meter double counts energy.

For example, a rise from 67% to 75% in a 64.8 kWh battery adds 5.184 kWh to the battery total. At 90% efficiency, the estimated charger input is 5.76 kWh. Change **Settings → Devices & services → Pleos Vehicle Data → Configure → Freshness and privacy → Estimated charging efficiency** to adjust the assumption for new sessions. Existing sessions and past totals keep their original efficiency.

### How sessions are counted

A session requires a connected plug, a positive charging flag and an active charging status. A lower plugged-in percentage observed within the preceding hour can supply the starting point. Otherwise counting starts at the first active report. Only increases above the session's previous highest percentage add energy. An idle or scheduled report ends the session. A changed capacity, a gap over 24 hours or movement detected by matching odometer reports ends it at the last observation with `interrupted: true`.

When a vehicle goes quiet during charging, a later idle report can arrive hours after charging finished. The integration saves the latest completion estimate from an active report across reloads. If the idle report confirms a rise to the charging target (100% if no target is known), and the estimate falls strictly between the last active report and the idle report, `ended_at` uses that estimate and `ended_at_estimated` is true. A revised estimate replaces the previous one. An observed interruption, changed target without a new estimate, or continued charging past the estimate prevents using that forecast.

For example, a 23:24 report with 125 minutes remaining and a full battery reported at 07:35 gives an estimated finish of 01:29. Duration and session average power use that finish. The original battery report time remains in `reported_at`. Use this for deduplication. Cost trackers can use `ended_at` to limit the final pricing interval. Energy totals and the time the completion event fires are unchanged. Older saved summaries may lack the flag.

The session attributes include `started_at`, `duration_s`, `start_soc`, `end_soc`, `peak_soc`, `battery_capacity_kwh`, `efficiency` (percent), `battery_energy_kwh` and `input_energy_kwh`. The completed session adds `ended_at`, `ended_at_estimated` and `interrupted`. The `pleos_vehicle_data_charging_session_completed` event carries the summary, `vehicle_id` and `device_id` after the session is saved. Filter on `interrupted: false` for normal stops.

Timestamps bound the observed interval and can include waiting time. Polling can miss short sessions, driving between reports or part of a charge. Rounded percentages, battery ageing and variable charging losses affect accuracy. Use a charger meter for billing. Repeated and older reports do not increase totals. Checkpoints survive restarts and temporary vehicle absence. Removing the integration entry clears them.

### Estimated charging power

**Estimated battery charging power** and **Estimated charger input power** show average kW between two active charging reports. The calculation uses vehicle timestamps, so repeated polling of one report does not change the interval. Both sensors expose `interval_start` and `interval_seconds` when an estimate is available.

For example, a 64.8 kWh battery rising from 67% to 77% in one hour gains 6.48 kWh. The average battery power is **6.48 kW** and the input estimate at 90% efficiency is **7.20 kW**. These are two views of the same charge. Use the cumulative energy sensors for totals.

A fresh idle report gives zero. An active report needs a positive gain from the previous session high, two active observations 1–60 minutes apart and no detected drive or capacity change. A flat percentage can hide a small gain, so an inconclusive interval shows unknown. Stale and out-of-order reports cannot supply a current estimate. The next poll updates the values.

Current and completed session summaries also include `average_battery_power_kw` and `average_input_power_kw` using the session duration when energy and elapsed time are positive. That interval may include waiting time. Rounded percentages, delayed reports and fluctuating charging losses limit accuracy.

## Data freshness and retained readings

Status endpoints have reporting-time and data-age sensors when the vehicle supplies a valid timestamp. Readings stay visible while the car is parked; check `reported_at`, `data_age_minutes` and `data_stale` for their age. Turning off location in the [options](configuration.md#options) disables both location requests and GPS tracking.

If the account request fails, vehicle entities become unavailable, including the GPS tracker and Trip event entity. The **Connection** sensor reports the failure and **Last successful poll** does not advance. Downloaded diagnostics can still contain cached data and show `last_update_success: false`; `using_last_data` describes the retained diagnostic cache, not entity availability.

If one endpoint fails, its current vehicle measurements become unavailable while healthy endpoints continue to update. Endpoint diagnostics show the error. Last-trip readings and cumulative EV consumption describe historical data and can retain their previous results while the account remains reachable. Each endpoint logs its failure once and logs recovery once.

A successful response that omits a current reading, contains an invalid value or lacks a valid reporting time makes that current entity unknown. This includes ranges and tyre pressures restored only from storage. Cached data is preserved in diagnostics and storage; it is not used as the current entity state. Successful responses containing an old but valid parked-car report remain available with their original timestamp and age. Automations requiring recent information should check both entity state and `data_stale`.

## Entity names

Entities use names such as **AC charge limit** and **Cabin fan speed**; historical readings include **(last trip)**. Name changes preserve existing IDs and customised names. Entity labels support Home Assistant translations, with English included. New IDs use the English name regardless of your display language.

Existing entities for undocumented fields use **Legacy reading ({field})**, with a stable technical field identifier such as `batteries_charge_newfield`. The label can be translated; the identifier remains unchanged because the API field has no documented meaning to translate. This replaces the previous generated English display name when the field is returned, while preserving custom names, IDs, user units, precision, labels, and enabled/disabled or hidden choices. Registry-only entries for absent fields are left intact and adopt the label when the field returns. This does not make the field officially supported or enable discovery of new undocumented entities.

## Units

Status readings use the unit returned by the API. For example, the [odometer response](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-vehicle-operation-status) can report `km`, `mile`, `meter` or `feet`; these become Home Assistant's `km`, `mi`, `m` or `ft`. Trip odometer samples are documented in kilometres.

Some vehicles return a kilometre odometer value labelled `mile` ([#6](https://github.com/jouwdan/ha-pleos/issues/6)). If **Driving status API → data.odometer** contains `5177.5` with unit `mile`, but the car shows about `3217` miles, select that car under **Configure → Vehicle status → Correct odometer kilometres labelled as miles**. Home Assistant will interpret the value as `5177.5 km` and display about `3217.15 mi` when miles are selected. Raw API diagnostics and archives stay unchanged; the corrected Odometer entity includes `api_unit_of_measurement: mi`.

Leave this option empty for correctly reported odometers. It applies only to the selected cars' snapshot odometers labelled miles; trip data and other units are unaffected. Clear the selection if Pleos fixes the underlying data. Existing history and statistics are not rewritten. A correction changes the recorded total, so check **Developer tools → Statistics** for affected odometer totals after enabling it.

Home Assistant converts readings for your unit preferences. To display miles, open the odometer entity's settings and set **Unit of measurement** to **mi**. This converts both the number and label: **1,609.344 km = 1,000 mi**. If a reading differs from the car or app, compare its value and unit with `data.odometer` on the **Driving status API** sensor and include both in an issue report.

## Tyre pressures

Tyre pressure sensors, including last-trip readings, default to **psi**. To use **bar**, open the entity's settings and set **Unit of measurement** to **bar**. An explicit unit choice is preserved; Home Assistant converts both the value and label. For example, **3 bar is approximately 43.5 psi**. Raw API values and units remain unchanged in diagnostics and archives.

The last valid snapshot pressure is saved separately for each tyre and vehicle, including across restarts. If a parked-car report omits a pressure or supplies an invalid value or timestamp, the current entity becomes unknown. A failed status request makes it unavailable. The saved value remains in diagnostics/storage, marked `last_known: true` and `data_stale: true`, with its original reporting time. A new valid pressure replaces it, including a valid zero. The **Vehicle status API** sensor continues to show request errors.

After a reload, the account request must succeed before saved values can be restored to the diagnostic cache. Removing a vehicle from the account clears its saved pressures; removing the integration clears this data too. A failed request alone never clears this storage.

## Driving ranges

Range readings accept both `mile` and `miles`, alongside `km`, `meter` and `feet`. Home Assistant converts their values for your selected display unit.

When the API returns several ranges with the same type, each has its own sensor. The existing unnumbered sensor shows the first entry of that type; subsequent entries are named **Plug-in hybrid range 2**, **Plug-in hybrid range 3**, and so on. Previously, the last entry overwrote the earlier ones. Numbering follows the API's order, including entries whose values are missing or invalid; it does not identify petrol versus electric range. If the API changes the order, the numbered readings follow that change.

The last valid range and its native unit are saved per vehicle and sensor, including across restarts. If a later successful response omits it, contains a dash or an invalid value, or lacks a valid timestamp, the current entity becomes unknown. A failed powertrain request makes it unavailable. The saved range remains in diagnostics/storage with its original reporting time and `last_known: true`, `data_stale: true`. A new valid reading becomes the current state again. Raw API diagnostics and archives remain unchanged, and the **Powertrain status API** sensor still reports request errors.

After a reload, the account request must succeed before saved ranges can be restored to the diagnostic cache. Removing a vehicle from the API's vehicle list clears its saved ranges; removing the integration clears this saved data too. A failed request alone never clears this storage.

## API coverage

All ten common Vehicle Data API endpoints are queried. Fields appear when the API supplies valid values for the vehicle.

| API | Endpoint suffix | Exposed data |
| --- | --- | --- |
| [Battery charging](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-battery-charging-status) | `batteries` | Plug connection, charging state, charge percentage, capacity, charge targets and remaining charge time |
| [Powertrain status](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-powertrain-status) | `powertrains` | Fuel level, battery percentage and remaining range |
| [Location](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-location-info) | `locations` | Coordinates, coordinate system, altitude, heading and speed; GPS tracker for valid WGS84 coordinates |
| [Driving status](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-vehicle-operation-status) | `driving` | Ignition, power states, sleep mode, odometer and parking position |
| [Vehicle status](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-vehicle-status) | `status` | Doors, bonnet, boot, sunroof, tyres, warnings (full list and count as attributes), climate, defrost, steering-wheel heat, seats and outside temperature |
| [Freezer status](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-freezer-status) | `freezer` | Operation state and temperature |
| [Powertrain trips](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-powertrain-data) | `powertrains/data` | Battery voltage, engine oil temperature and RPM samples |
| [Speed trips](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-speed-data) | `speed` | Dashboard speed, units and four wheel-speed series |
| [Driving trips](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-vehicle-operation-data) | `driving/data` | Ignition, mileage, trip distance, acceleration, yaw, ISLA settings, seat belts, steering and gear samples |
| [Vehicle status trips](https://document.pleos.ai/en/api-reference/vehicle-data-api/vehicle-data-api/common/get-vehicle-data) | `status/data` | Door, lamp, tyre-pressure, low-fuel-warning and outside-temperature samples |

Each endpoint has an **API diagnostic sensor**, disabled by default for new entities, showing `available`, `no_data`, `error` or `disabled`. Permission and unregistered-vehicle errors show `error`; code `4045` means `no_data`. The `data` attribute holds the complete vehicle payload, including fields without a dedicated sensor, and `api_metadata` holds response metadata.

The `rejected_values` and `rejected_examples` attributes explain discarded readings, such as values outside the documented range or in an unknown unit. Empty fields and the API's `invalid` markers are not counted. Debug logs include the field and reason without the raw value. The **Vehicle information** sensor exposes VIN, nickname, model and powertrain details, plus other fields returned by Get Vehicles.

Pleos API communication is provided by the independent [`pleos-client`](https://github.com/jouwdan/pleos-client) Python library. Optional provider requests use the separate [`nominatim-reverse-client`](https://github.com/jouwdan/nominatim-reverse-client) library. Home Assistant installs the pinned dependencies automatically. Entities, polling schedules, caches, trip history and diagnostics remain in this integration.
