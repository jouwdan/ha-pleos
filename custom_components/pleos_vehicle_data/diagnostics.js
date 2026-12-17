// Read only the capability reports already supplied by Home Assistant.
const problems = new Set(["invalid", "rejected", "error", "invalid_timestamp"]);
const missing = new Set(["missing", "null", "no_data"]);

function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function badge(status) {
  const tone = status === "active" || problems.has(status) ? "bad" : missing.has(status) ? "missing" :
    ["available", "reported", "inactive"].includes(status) ? "good" :
    status === "configured" ? "custom" : status === "stale" ? "stale" : "other";
  return element("span", status.replaceAll("_", " "), "badge " + tone);
}

class PleosDiagnostics extends HTMLElement {
  constructor() {
    super();
    this.closedGroups = new Set();
    const root = this.attachShadow({mode: "open"});
    // Only the static shell is HTML. All names and field labels use textContent.
    root.innerHTML = `
      <style>
        :host {display:block; height:100%; overflow:auto; color:var(--primary-text-color);
          background:var(--primary-background-color); font: 15px/1.5 var(--primary-font-family,sans-serif)}
        header {background:var(--card-background-color); display:flex; align-items:center; gap:12px;
          padding:8px 16px; min-height:44px; border-bottom:1px solid var(--divider-color); font-size:20px}
        main {max-width:1120px; margin:auto; padding:clamp(12px,3vw,32px)}
        button {background:none; border:none; color:inherit; cursor:pointer; padding:8px; line-height:0}
        .controls {display:flex; flex-wrap:wrap; gap:12px; margin-bottom:18px}
        select,input {flex:1 1 185px; min-width:0; max-width:100%; box-sizing:border-box;
          background:var(--card-background-color); border:1px solid var(--divider-color);
          border-radius:10px; padding:12px; color:inherit; font:inherit}
        #stats {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(132px,42%),1fr)); gap:10px}
        article, details {background:var(--card-background-color); border-radius:14px;
          border:1px solid var(--divider-color); overflow:hidden}
        article {padding:14px 16px; color:var(--secondary-text-color); font-size:13px}
        strong {display:block; font-size:25px; color:var(--primary-text-color); font-weight:600}
        p {color:var(--secondary-text-color); font-size:14px; margin:14px 0 20px}
        #warnings {margin:18px 0; border:1px solid var(--divider-color); border-radius:14px;
          background:var(--card-background-color); overflow:hidden}
        h2 {font-size:18px; margin:0 0 10px}
        #warnings h2 {display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin:14px 16px 0}
        #warnings p {margin:6px 16px 14px}
        #warnings .badge {text-transform:capitalize}
        #warnings .active {background:color-mix(in srgb,#e94a53 6%,transparent); font-weight:600}
        #warnings .warning-list {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,325px),1fr))}
        #groups {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,345px),1fr));
          align-items:start; gap:14px}
        summary {cursor:pointer; padding:16px; font-weight:600}
        summary .badge {float:right}
        .row {display:flex; align-items:center; justify-content:space-between; gap:8px;
          border-top:1px solid var(--divider-color); padding:10px 16px; font-size:14px; overflow-wrap:anywhere}
        small {display:block; color:var(--secondary-text-color)}
        .badge {flex:none; font-size:12px; font-weight:500; padding:3px 9px; border-radius:16px;
          background:color-mix(in srgb,var(--tone) 13%,transparent)}
        .badge::first-letter {text-transform:uppercase}
        .badge::before {content:""; display:inline-block; width:8px; height:8px; border-radius:50%;
          background:var(--tone); margin-right:6px}
        .good {--tone:#16a575} .missing {--tone:#e7b015} .bad {--tone:#e94a53}
        .stale {--tone:#ec8126} .custom {--tone:#398aec} .other {--tone:#9299a3}
      </style>
      <header><button type="button" aria-label="Toggle sidebar" hidden>
        <svg viewBox="0 0 24 24" width="24" height="24" fill="currentColor"><path d="M3 5h18v2H3zm0 6h18v2H3zm0 6h18v2H3z"/></svg>
      </button>Pleos Diagnostics</header>
      <main>
        <div class="controls">
          <select id="vehicle" aria-label="Vehicle"></select>
          <input type="search" placeholder="Search fields, warnings or endpoints" aria-label="Search fields, warnings or endpoints">
          <select id="filter" aria-label="Filter by status">
            <option value="all">All field statuses</option>
            <option value="missing">Missing, null or no data</option>
            <option value="issues">Errors, invalid or rejected</option>
            <option value="stale">Stale endpoints</option>
            <option value="configured">Configured values</option>
            <option value="reported">Reported fields</option>
          </select>
        </div>
        <div id="stats"></div>
        <section id="warnings" aria-label="Vehicle Warnings"></section>
        <h2>Field availability</h2>
        <p role="status"></p>
        <div id="groups"></div>
      </main>`;
    this.menu = root.querySelector("button");
    this.menu.onclick = () => this.dispatchEvent(new CustomEvent("hass-toggle-menu", {bubbles:true, composed:true}));
    this.vehicle = root.querySelector("#vehicle");
    this.search = root.querySelector("input");
    this.filter = root.querySelector("#filter");
    this.vehicle.onchange = () => {
      this.closedGroups.clear();
      this.shadowRoot.querySelector("#groups").replaceChildren();
      this.render();
    };
    this.filter.onchange = this.search.oninput = () => this.render();
  }

  set narrow(value) {
    this.menu.hidden = !value;
  }

  set hass(hass) {
    if (this.registry === hass.entities && this.reports &&
        this.reports.every((report, i) => report === hass.states[this.ids[i]])) return;
    this.registry = hass.entities;
    this.ids = Object.values(hass.entities || {}).filter(entity =>
      entity.platform === "pleos_vehicle_data" && entity.translation_key === "vehicle_capabilities"
    ).map(entity => entity.entity_id).sort();
    this.reports = this.ids.map(id => hass.states[id]);
    const selected = this.vehicle.value;
    const names = this.reports.map((report, i) => report?.attributes.friendly_name || this.ids[i]);
    this.vehicle.replaceChildren(...names.map((name, i) =>
      new Option(names.indexOf(name) === names.lastIndexOf(name) ? name : name + " · " + this.ids[i], this.ids[i])));
    if (this.ids.includes(selected)) this.vehicle.value = selected;
    this.render();
  }

  renderWarnings(attrs, query) {
    const section = this.shadowRoot.querySelector("#warnings");
    const flags = Object.entries(attrs.vehicle_warnings || {});
    const active = flags.filter(([, value]) => value === "active").length;
    const unknown = flags.filter(([, value]) => value === "unknown").length;
    const status = attrs.endpoint_status?.["Vehicle status"] || "unknown";
    const title = element("h2", "Vehicle Warnings");
    title.append(badge(status));
    section.append(title);
    const date = new Date(attrs.warnings_reported_at || "");
    if (!flags.length || !Number.isFinite(date.getTime())) {
      section.append(element("p", "No valid warning report. Warning states are unknown."));
    } else {
      const note = element("p", active + " active · " + (flags.length - active - unknown) +
        " inactive · " + unknown + " unknown · Reported " + date.toLocaleString());
      if (status === "stale") note.append(" · These are past observations.");
      if (attrs.unmapped_warning_count) note.append(" · Additional unmapped codes: " + attrs.unmapped_warning_count);
      section.append(note);
    }
    const list = element("div", "", "warning-list");
    flags.sort(([a, x], [b, y]) => Number(y === "active") - Number(x === "active") || a.localeCompare(b));
    for (const [name, value] of flags) {
      if (!name.toLowerCase().includes(query)) continue;
      const row = element("div", "", value === "active" ? "row active" : "row");
      row.append(element("span", name), badge(value));
      list.append(row);
    }
    if (flags.length && !list.childElementCount) section.append(element("p", "No matching warnings."));
    section.append(list);
  }

  render() {
    const report = this.reports[this.vehicle.selectedIndex];
    const stats = this.shadowRoot.querySelector("#stats");
    const message = this.shadowRoot.querySelector("[role=status]");
    const groups = this.shadowRoot.querySelector("#groups");
    for (const group of groups.children) {
      if (group.open) this.closedGroups.delete(group.dataset.name);
      else this.closedGroups.add(group.dataset.name);
    }
    this.shadowRoot.querySelector("#warnings").replaceChildren();
    stats.replaceChildren();
    groups.replaceChildren();
    if (!report?.attributes.capabilities || ["unknown", "unavailable"].includes(report.state)) {
      message.textContent = "No report available. Check that the Vehicle capabilities sensor is enabled and Pleos is connected.";
      return;
    }
    const {capabilities, endpoint_status: health = {}, configured_inputs = {}, retained_fields = []} = report.attributes;
    const endpoints = Object.entries(capabilities);
    const statuses = endpoints.flatMap(([, fields]) => Object.values(fields));
    const metric = (value, title) => {
      const card = element("article", title);
      card.prepend(element("strong", value));
      stats.append(card);
    };
    metric(report.state + " / " + statuses.length, "Fields reported");
    metric(statuses.filter(s => missing.has(s)).length, "Missing or empty");
    metric(Object.values(health).filter(s => s === "stale").length, "Stale endpoints");
    metric(statuses.filter(s => problems.has(s)).length, "Fields with errors");

    const query = this.search.value.trim().toLowerCase();
    this.renderWarnings(report.attributes, query);
    const filter = this.filter.value;
    let count = 0;
    for (const [name, fields] of endpoints) {
      const status = health[name] || "unknown";
      const rows = Object.entries(fields).filter(([field, value]) => {
        if (!(name + " " + field).toLowerCase().includes(query)) return false;
        if (filter === "missing") return missing.has(value);
        if (filter === "issues") return problems.has(value) || problems.has(status);
        if (filter === "stale") return status === "stale";
        return filter === "all" || value === filter;
      });
      if (!rows.length) continue;
      count += rows.length;
      const group = document.createElement("details");
      group.open = !this.closedGroups.has(name);
      group.dataset.name = name;
      const summary = element("summary", name);
      summary.prepend(badge(status));
      group.append(summary);
      for (const [field, value] of rows) {
        const key = name + ": " + field;
        const label = element("span", field);
        if (configured_inputs[key]) label.append(element("small", "Pleos input: " + configured_inputs[key]));
        if (retained_fields.includes(key)) label.append(element("small", "Previous reading retained"));
        const row = element("div", "", "row");
        row.append(label, badge(value));
        group.append(row);
      }
      groups.append(group);
    }
    message.textContent = count ? "Showing " + count + " fields. Reported values can be stale. Missing fields do not establish vehicle support."
      : "No matching fields. Try another status or clear the search.";
  }
}

if (!customElements.get("pleos-diagnostics-panel")) {
  customElements.define("pleos-diagnostics-panel", PleosDiagnostics);
}
