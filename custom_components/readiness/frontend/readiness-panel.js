import { LitElement, html, css, nothing, svg } from "./lit-core.min.js";

/* Readiness sidebar panel.
 *
 * Subscribes to `readiness/subscribe` (full state + engine result, pushed on
 * every change) and sends every edit as `readiness/apply {op, data}` - the
 * same ops the services, to-do lists and notification actions use.
 */

const TABS = [
  ["overview", "Overview", "mdi:view-dashboard"],
  ["stock", "Stock", "mdi:package-variant"],
  ["kits", "Kits", "mdi:bag-personal"],
  ["household", "Household", "mdi:home-account"],
  ["tasks", "Tasks", "mdi:clipboard-clock"],
  ["plan", "Plan", "mdi:printer"],
  ["outage", "Outage", "mdi:power-plug-off"],
];

const STATUS_LABEL = { ok: "On target", warn: "Short", bad: "Low", off_season: "Out of season" };
const PER_LABEL = {
  person_day: "per person per day",
  household_day: "per household per day",
  pet_day: "per pet per day",
  person: "per person",
  pet: "per pet",
  household: "per household",
};

const fmt = (n, d = 1) =>
  n === null || n === undefined || Number.isNaN(n) ? "–" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d });
const clone = (o) => JSON.parse(JSON.stringify(o ?? null));
const today = () => new Date().toISOString().slice(0, 10);
const daysUntil = (iso) => (iso ? Math.round((new Date(iso) - new Date(today())) / 86400000) : null);
const joinNames = (a) => (a.length <= 1 ? a[0] || "" : `${a.slice(0, -1).join(", ")} & ${a[a.length - 1]}`);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

class ReadinessPanel extends LitElement {
  static properties = {
    hass: { attribute: false },
    narrow: { type: Boolean },
    panel: { attribute: false },
    _data: { state: true },
    _meta: { state: true },
    _tab: { state: true },
    _dialog: { state: true },
    _filter: { state: true },
    _search: { state: true },
    _draft: { state: true },
    _toast: { state: true },
    _openKit: { state: true },
  };

  constructor() {
    super();
    this._tab = this._initialTab();
    this._filter = null;
    this._search = "";
    this._dialog = null;
    this._draft = null;
    this._openKit = null;
  }

  _initialTab() {
    const hash = (location.hash || "").slice(1);
    return TABS.some(([id]) => id === hash) ? hash : "overview";
  }

  // ------------------------------------------------------------------ data

  updated(changed) {
    if (changed.has("hass") && this.hass && !this._unsub && !this._subscribing) this._subscribe();
    if (this._focusScan) {
      const input = this.renderRoot.querySelector("#rd-barcode");
      if (input) {
        input.focus();
        this._focusScan = false;
      }
    }
  }

  async _subscribe() {
    this._subscribing = true;
    try {
      this._unsub = await this.hass.connection.subscribeMessage((msg) => {
        if (msg.meta) this._meta = msg.meta;
        this._data = { state: msg.state, result: msg.result };
        if (this._tab === "household" && !this._draft) this._resetDraft();
      }, { type: "readiness/subscribe" });
    } catch (err) {
      this._notify(`Couldn't connect to Readiness: ${err.message || err}`);
    } finally {
      this._subscribing = false;
    }
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    if (this._unsub) {
      this._unsub();
      this._unsub = null;
    }
    this._releaseScanner();
  }

  async _apply(op, data = {}, success) {
    try {
      const res = await this.hass.callWS({ type: "readiness/apply", op, data });
      if (success) this._notify(success);
      return res;
    } catch (err) {
      this._notify(err.message || String(err));
      throw err;
    }
  }

  _notify(text) {
    this._toast = text;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => (this._toast = null), 3500);
  }

  _go(tab, filter) {
    this._tab = tab;
    if (filter !== undefined) this._filter = filter;
    if (tab === "household" || tab === "plan") this._resetDraft();
    history.replaceState(null, "", `#${tab}`);
    this.renderRoot?.querySelector(".content")?.scrollTo?.(0, 0);
  }

  _resetDraft() {
    if (!this._data) return;
    const s = this._data.state;
    this._draft = { household: clone(s.household), plan: clone(s.plan), dirty: false };
  }

  get _s() {
    return this._data.state;
  }
  get _r() {
    return this._data.result;
  }

  // ------------------------------------------------------------------ render

  render() {
    if (!this._data || !this._meta) {
      return html`<div class="loading"><ha-icon icon="mdi:shield-home"></ha-icon><span>Loading Readiness…</span></div>`;
    }
    const outage = this._r.outage?.active;
    return html`
      <div class="toolbar">
        ${this.narrow ? html`<ha-menu-button .hass=${this.hass} .narrow=${this.narrow}></ha-menu-button>` : nothing}
        <div class="title"><ha-icon icon="mdi:shield-home"></ha-icon>Readiness</div>
        ${outage
          ? html`<button class="pill danger" @click=${() => this._go("outage")}>
              <ha-icon icon="mdi:power-plug-off"></ha-icon>Outage · day ${this._r.outage.day}
            </button>`
          : nothing}
      </div>
      <nav class="tabs">
        ${TABS.map(
          ([id, label, icon]) => html`<button class=${this._tab === id ? "tab active" : "tab"} @click=${() => this._go(id)}>
            <ha-icon icon=${icon}></ha-icon><span>${label}</span>
            ${id === "stock" && this._r.to_sort?.length ? html`<span class="badge">${this._r.to_sort.length}</span>` : nothing}
          </button>`
        )}
      </nav>
      <div class="content">
        <div class="inner">${this._renderTab()}</div>
      </div>
      ${this._dialog ? this._renderDialog() : nothing}
      ${this._toast ? html`<div class="toast">${this._toast}</div>` : nothing}
    `;
  }

  _renderTab() {
    switch (this._tab) {
      case "stock":
        return this._renderStock();
      case "kits":
        return this._renderKits();
      case "household":
        return this._renderHousehold();
      case "tasks":
        return this._renderTasks();
      case "plan":
        return this._renderPlan();
      case "outage":
        return this._renderOutage();
      default:
        return this._renderOverview();
    }
  }

  // ------------------------------------------------------------------ overview

  _renderOverview() {
    const r = this._r;
    const s = this._s;
    const hasHousehold = s.household.people.length > 0;
    if (!hasHousehold) {
      return html`
        <div class="card hero empty">
          <ha-icon class="big" icon="mdi:home-heart"></ha-icon>
          <h2>Could your household manage ${r.target_days} days without power, water or shops?</h2>
          <p>
            Readiness works out what you need from Nordic, EU and UK government guidance, scaled to your
            family and pets, then tracks your stock, grab bags and car kit against it.
          </p>
          <button class="primary" @click=${() => this._go("household")}>
            <ha-icon icon="mdi:account-plus"></ha-icon>Add your household
          </button>
        </div>
      `;
    }
    const days = r.days_covered ?? 0;
    const pct = Math.min(1, days / r.target_days);
    const status = r.target_met ? "ok" : pct >= 0.5 ? "warn" : "bad";
    const actions = this._nextActions();
    const profileName = this._meta.profiles.find((p) => p.id === r.profile)?.name;

    return html`
      <div class="grid hero-grid">
        <div class="card hero">
          ${this._gauge(pct, status, html`<div class="gauge-num">${fmt(days)}</div>
            <div class="gauge-sub">of ${r.target_days} days</div>`)}
          <div class="hero-text">
            <div class="status-line ${status}">
              ${r.target_met ? "You're on target" : "Not on target yet"}
            </div>
            ${r.weakest && !r.target_met
              ? html`<p>
                    Weakest link: <b>${r.weakest.name}</b>${r.weakest.limited_to ? html` for <b>${r.weakest.limited_to}</b>` : nothing}
                    ${r.weakest.days !== null ? html` · ${fmt(r.weakest.days)} days` : html` · ${Math.round(r.weakest.ratio * 100)}%`}
                  </p>
                  <button class="primary" @click=${() => this._fixWeakest()}>
                    <ha-icon icon="mdi:auto-fix"></ha-icon>Fix it
                  </button>`
              : html`<p>Everything critical covers ${r.target_days} days. Keep it rotated.</p>`}
            <div class="muted small">
              Score ${r.score}% · ${profileName}
              ${r.target_days < r.recommended_days
                ? html`<br /><span class="warn-text">Guidance recommends at least ${r.recommended_days} days.</span>`
                : nothing}
            </div>
          </div>
        </div>
        <div class="card">
          <h3>Next actions</h3>
          ${actions.length
            ? html`<ul class="actions">${actions.slice(0, 7).map((a) => html`<li @click=${a.go}>
                  <ha-icon icon=${a.icon} class=${a.cls || ""}></ha-icon><span>${a.text}</span><ha-icon icon="mdi:chevron-right" class="chev"></ha-icon>
                </li>`)}</ul>`
            : html`<p class="muted">Nothing to do - nice.</p>`}
        </div>
      </div>

      <h3 class="section">Categories</h3>
      <div class="tiles">
        ${Object.entries(r.categories).map(([id, c]) => this._tile(id, c))}
      </div>

      <div class="grid two">
        <div class="card">
          <h3>Kits</h3>
          ${r.kits.length
            ? r.kits.map((k) => html`<div class="kit-row" @click=${() => { this._openKit = k.id; this._go("kits"); }}>
                  <ha-icon icon=${this._s.kits.find((x) => x.id === k.id)?.icon || "mdi:bag-checked"}></ha-icon>
                  <span class="grow">${k.name}</span>
                  ${k.check_due ? html`<span class="chip warn">Check due</span>` : nothing}
                  ${this._bar(k.ready_pct / 100, k.ready_pct === 100 ? "ok" : k.ready_pct >= 50 ? "warn" : "bad", `${k.ready_pct}%`)}
                </div>`)
            : html`<p class="muted">No grab bags or car kit yet.</p>
                <button @click=${() => this._go("kits")}><ha-icon icon="mdi:plus"></ha-icon>Create a kit</button>`}
        </div>
        <div class="card">
          <h3>Expiring</h3>
          ${[...r.expired, ...r.expiring].length
            ? html`<ul class="list">${[...r.expired, ...r.expiring].slice(0, 8).map((e) => html`<li>
                  <span class="grow">${e.name}${e.kit ? html` <span class="muted">· ${e.kit}</span>` : nothing}</span>
                  <span class="chip ${e.days_left < 0 ? "bad" : e.days_left <= 7 ? "warn" : ""}">
                    ${e.days_left < 0 ? "Expired" : e.days_left === 0 ? "Today" : `${e.days_left} d`}
                  </span></li>`)}</ul>`
            : html`<p class="muted">Nothing expiring in the next ${this._warnDays()} days.</p>`}
        </div>
      </div>
    `;
  }

  _warnDays() {
    return 30;
  }

  _nextActions() {
    const r = this._r;
    const out = [];
    const toSort = r.to_sort?.length || 0;
    if (toSort) out.push({ icon: "mdi:tray-full", cls: "warn", text: `${toSort} scanned product${toSort > 1 ? "s" : ""} to sort`, go: () => this._go("stock") });
    for (const s of r.shopping.filter((x) => x.category !== "kit").slice(0, 4)) {
      const item = s.item_id && this._s.items.find((i) => i.id === s.item_id);
      out.push({ icon: "mdi:cart-plus", cls: s.critical ? "bad" : "warn", text: s.summary,
        go: () => { this._go("stock", s.category); if (item) this._openItemDialog(item); } });
    }
    for (const e of r.expired.slice(0, 2)) out.push({ icon: "mdi:calendar-remove", cls: "bad", text: `Replace expired ${e.name}`, go: () => this._go(e.kit ? "kits" : "stock") });
    for (const t of r.tasks_due.slice(0, 2)) out.push({ icon: t.icon || "mdi:clipboard-clock", cls: "warn", text: t.name, go: () => this._go("tasks") });
    for (const k of r.kits.filter((k) => k.check_due).slice(0, 2)) out.push({ icon: "mdi:bag-checked", cls: "warn", text: `Check ${k.name}`, go: () => { this._openKit = k.id; this._go("kits"); } });
    for (const m of r.meds.filter((m) => m.reorder_due)) out.push({ icon: "mdi:pill", cls: "bad", text: `Reorder ${m.name} (${m.owner})`, go: () => this._go("household") });
    for (const c of r.checks_due.slice(0, 2)) out.push({ icon: "mdi:magnify-scan", text: `Check ${c.name}`, go: () => this._go("stock") });
    return out;
  }

  _fixWeakest() {
    const w = this._r.weakest;
    if (!w) return;
    if (w.key.startsWith("med:")) return this._go("household");
    const row = this._r.requirements.find((q) => q.key === w.key);
    const itemId = row?.short_groups?.[0]?.item_id
      || this._r.shopping.find((s) => s.key === `req:${w.key}`)?.item_id;
    const item = itemId && this._s.items.find((i) => i.id === itemId);
    if (item) {
      this._go("stock", item.category);
      return this._openItemDialog(item);
    }
    if (w.key.startsWith("staple:")) return this._go("household");
    this._go("stock", w.category);
    const preset = this._meta.presets.find((p) => p.provides?.[w.key]);
    this._openItemDialog(null, preset);
  }

  _tile(id, c) {
    const meta = this._meta.categories[id];
    const value = c.days !== null && c.days !== undefined ? `${fmt(c.days)} d` : `${Math.round(Math.min(c.ratio, 1) * 100)}%`;
    return html`<button class="tile ${c.status}" @click=${() => this._go("stock", id)}>
      <div class="tile-top"><ha-icon icon=${meta.icon}></ha-icon>${c.critical ? html`<span class="dot" title="Critical"></span>` : nothing}</div>
      <div class="tile-value">${c.status === "off_season" ? "–" : value}</div>
      <div class="tile-label">${meta.label}</div>
      ${this._bar(c.status === "off_season" ? 0 : Math.min(c.ratio, 1), c.status)}
    </button>`;
  }

  _gauge(pct, status, inner) {
    const R = 52;
    const C = 2 * Math.PI * R;
    return html`<div class="gauge">
      ${svg`<svg viewBox="0 0 120 120">
        <circle cx="60" cy="60" r=${R} class="gauge-bg"></circle>
        <circle cx="60" cy="60" r=${R} class="gauge-fg ${status}" stroke-dasharray=${`${C * pct} ${C}`} transform="rotate(-90 60 60)"></circle>
      </svg>`}
      <div class="gauge-inner">${inner}</div>
    </div>`;
  }

  _bar(pct, status, label) {
    return html`<div class="bar-wrap">
      <div class="bar"><div class="bar-fill ${status}" style="width:${Math.max(0, Math.min(1, pct)) * 100}%"></div></div>
      ${label ? html`<span class="bar-label">${label}</span>` : nothing}
    </div>`;
  }

  // ------------------------------------------------------------------ stock

  _renderStock() {
    const cats = this._meta.categories;
    const q = this._search.trim().toLowerCase();
    const items = this._s.items.filter(
      (i) => (!this._filter || i.category === this._filter) && (!q || `${i.name} ${i.location}`.toLowerCase().includes(q))
    );
    const reqs = this._r.requirements.filter((r) => !this._filter || r.category === this._filter);
    const grouped = {};
    for (const i of items) (grouped[i.category] ??= []).push(i);

    return html`
      <div class="row wrap gap">
        <input class="search grow" type="search" placeholder="Search stock…" .value=${this._search} @input=${(e) => (this._search = e.target.value)} />
        <button class="primary" @click=${() => this._openScan()}><ha-icon icon="mdi:barcode-scan"></ha-icon>Scan</button>
        <button @click=${() => this._openItemDialog()}><ha-icon icon="mdi:plus"></ha-icon>Add item</button>
      </div>
      ${this._renderToSort()}
      <div class="chips">
        <button class=${!this._filter ? "chip-btn active" : "chip-btn"} @click=${() => (this._filter = null)}>All</button>
        ${Object.entries(cats).map(([id, c]) => html`<button class=${this._filter === id ? "chip-btn active" : "chip-btn"} @click=${() => (this._filter = id)}>
            <ha-icon icon=${c.icon}></ha-icon>${c.label}</button>`)}
      </div>

      ${reqs.length
        ? html`<div class="card">
            <h3>${this._filter ? cats[this._filter].label : "All"} targets for ${this._r.target_days} days</h3>
            <div class="req-list">${reqs.map((r) => this._reqRow(r))}</div>
          </div>`
        : nothing}

      ${Object.keys(grouped).length
        ? Object.entries(grouped).map(([cat, rows]) => html`
            <h3 class="section"><ha-icon icon=${cats[cat]?.icon || "mdi:package"}></ha-icon>${cats[cat]?.label || cat}</h3>
            <div class="card flush">${rows.map((i) => this._itemRow(i))}</div>`)
        : html`<div class="card empty-small">
            <p class="muted">No stock ${this._filter ? `in ${cats[this._filter].label}` : "yet"}.</p>
            <button class="primary" @click=${() => this._openItemDialog()}><ha-icon icon="mdi:plus"></ha-icon>Add item</button>
          </div>`}
    `;
  }

  _reqRow(r) {
    const src = (r.sources || []).map((id) => this._meta.profiles.find((p) => p.id === id)?.name?.split(" (")[0]).filter(Boolean);
    return html`<div class="req ${r.status}">
      <div class="req-main">
        <div class="req-name">${r.name}${r.critical ? html`<span class="dot" title="Critical"></span>` : nothing}</div>
        <div class="muted small">
          ${r.daily !== null ? html`${fmt(r.daily, 2)} ${r.unit}/day · ` : nothing}need ${fmt(r.required)} ${r.unit}
          ${r.days !== null ? html` · lasts ${fmt(r.days)} days` : nothing}
          ${src.length ? html` · ${src.join(", ")}` : nothing}
        </div>
      </div>
      <div class="req-side">
        <div class="req-have">${fmt(r.have)} <span class="muted">/ ${fmt(r.required)} ${r.unit}</span></div>
        ${this._bar(r.status === "off_season" ? 0 : Math.min(r.ratio, 1), r.status)}
      </div>
      ${r.per_consumer?.length
        ? html`<div class="per-person">
            ${r.per_consumer.map((c) => html`<div class="pp">
              <ha-icon icon=${{ pet: "mdi:paw", load: c.id === "phones" ? "mdi:cellphone" : "mdi:power-plug" }[c.kind] || "mdi:account"}></ha-icon>
              <span class="pp-name">${c.name}</span>
              <span class="muted small pp-items grow">${c.items.length ? c.items.join(", ") : "nothing they can eat"}</span>
              ${this._bar(Math.min(c.days / this._r.target_days, 1), c.status, `${fmt(c.days)} d`)}
            </div>`)}
          </div>`
        : nothing}
    </div>`;
  }

  _itemRow(i) {
    const qty = i.batches.reduce((a, b) => a + (!b.expires || b.expires >= this._r.today ? Number(b.qty) : 0), 0);
    const next = i.batches.filter((b) => b.expires).map((b) => b.expires).sort()[0];
    const left = daysUntil(next);
    const provides = Object.entries(this._itemTotals(i))
      .map(([k, v]) => `${fmt(v)} ${this._unitFor(k)}`)
      .join(" · ");
    const linked = i.linked_entity;
    return html`<div class="item">
      <div class="item-main" @click=${() => this._openItemDialog(i)}>
        <div class="item-name">${i.name}</div>
        <div class="muted small">
          ${linked ? html`<ha-icon class="tiny" icon="mdi:link-variant"></ha-icon>${linked} · ` : nothing}
          ${this._eatersBadge(i) ? html`<span class="eaters"><ha-icon class="tiny" icon="mdi:account-group"></ha-icon>${this._eatersBadge(i)}</span> · ` : nothing}
          ${provides}${i.location ? html` · ${i.location}` : nothing}
        </div>
      </div>
      ${next ? html`<span class="chip ${left < 0 ? "bad" : left <= 30 ? "warn" : ""}">${left < 0 ? "Expired" : next}</span>` : nothing}
      ${linked
        ? html`<div class="qty">${fmt(qty)} <span class="muted">${i.unit}</span></div>`
        : html`<div class="stepper">
            <button class="icon" title="Use one (oldest first)" @click=${() => this._apply("item.adjust", { id: i.id, delta: -1 })}><ha-icon icon="mdi:minus"></ha-icon></button>
            <div class="qty">${fmt(qty)} <span class="muted">${i.unit}</span></div>
            <button class="icon" title="Add one" @click=${() => this._apply("item.adjust", { id: i.id, delta: 1 })}><ha-icon icon="mdi:plus"></ha-icon></button>
          </div>`}
    </div>`;
  }

  _unitFor(key) {
    return this._r.requirements.find((r) => r.key === key)?.unit || key;
  }

  _openItemDialog(item, preset) {
    const base = item
      ? { ...clone(item), _only: !!item.only_for?.length }
      : {
          only_for: [],
          not_for: [],
          also_for: [],
          _only: false,
          name: preset?.name || "",
          category: preset?.category || this._filter || "food",
          unit: preset?.unit || "pcs",
          provides: clone(preset?.provides || {}),
          batches: [],
          location: "",
          check_days: preset?.check_days || null,
          shelf_days: preset?.shelf_days || null,
          output: preset?.output || null,
          linked_entity: null,
          linked_factor: 1,
          _qty: 1,
          _expires: preset?.shelf_days ? this._addDays(preset.shelf_days) : "",
        };
    this._dialog = { type: "item", draft: base, isNew: !item };
  }

  _addDays(n) {
    const d = new Date();
    d.setDate(d.getDate() + Number(n));
    return d.toISOString().slice(0, 10);
  }

  _applyPreset(draft, name) {
    const p = this._meta.presets.find((x) => x.name === name);
    if (!p) return;
    Object.assign(draft, {
      name: p.name,
      category: p.category,
      unit: p.unit,
      provides: clone(p.provides || {}),
      check_days: p.check_days || null,
      shelf_days: p.shelf_days || null,
      output: p.output || null,
    });
    if (p.shelf_days) draft._expires = this._addDays(p.shelf_days);
    this.requestUpdate();
  }

  _itemDialog(d) {
    const draft = d.draft;
    const keys = [...new Set(this._r.requirements.filter((r) => !r.key.startsWith("med:")).map((r) => r.key))];
    const set = (k) => (e) => {
      draft[k] = e.target.type === "number" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value;
      this.requestUpdate();
    };
    const sensors = Object.keys(this.hass.states).filter((e) => e.startsWith("sensor.") || e.startsWith("input_number.") || e.startsWith("number."));
    return html`
      <h2>${d.isNew ? "Add stock item" : draft.name}</h2>
      ${d.isNew
        ? html`<label>Start from a preset
            <select @change=${(e) => this._applyPreset(draft, e.target.value)}>
              <option value="">Custom item…</option>
              ${Object.entries(this._groupPresets()).map(([cat, ps]) => html`<optgroup label=${this._meta.categories[cat]?.label || cat}>
                  ${ps.map((p) => html`<option value=${p.name}>${p.name}</option>`)}</optgroup>`)}
            </select></label>`
        : nothing}
      <div class="form-grid">
        <label class="span2">Name<input .value=${draft.name} @input=${set("name")} /></label>
        <label>Category
          <select @change=${set("category")}>
            ${Object.entries(this._meta.categories).map(([id, c]) => html`<option value=${id} ?selected=${draft.category === id}>${c.label}</option>`)}
          </select></label>
        <label>Unit<input .value=${draft.unit} @input=${set("unit")} placeholder="bottle, tin, pcs" /></label>
        <label class="span2">Location<input .value=${draft.location || ""} @input=${set("location")} placeholder="Garage shelf, under stairs…" /></label>
      </div>

      <h4>Each ${draft.unit || "unit"} provides</h4>
      <div class="provides">
        ${Object.entries(draft.provides || {}).map(([k, v]) => html`<div class="row gap">
            <select @change=${(e) => { const val = draft.provides[k]; delete draft.provides[k]; draft.provides[e.target.value] = val; this.requestUpdate(); }}>
              ${keys.map((key) => html`<option value=${key} ?selected=${key === k}>${this._reqName(key)}</option>`)}
            </select>
            <input type="number" step="any" .value=${String(v)} @input=${(e) => { draft.provides[k] = Number(e.target.value); this.requestUpdate(); }} />
            <span class="muted unit">${this._unitFor(k)}</span>
            <button class="icon" @click=${() => { delete draft.provides[k]; this.requestUpdate(); }}><ha-icon icon="mdi:close"></ha-icon></button>
          </div>`)}
        <button class="text" @click=${() => { const k = keys.find((x) => !(x in draft.provides)); if (k) { draft.provides[k] = 1; this.requestUpdate(); } }}>
          <ha-icon icon="mdi:plus"></ha-icon>Counts towards…</button>
      </div>

      ${this._whoEats(draft)}
      ${draft.category === "power" || draft.provides?.power_wh
        ? html`<label>Sockets
            <select @change=${(e) => { draft.output = e.target.value; this.requestUpdate(); }}>
              <option value="usb" ?selected=${(draft.output || "usb") === "usb"}>USB / 12 V only (phones, lights, radio)</option>
              <option value="ac" ?selected=${draft.output === "ac"}>Has mains sockets (can run appliances)</option>
            </select></label>`
        : nothing}

      ${d.isNew && !draft.linked_entity
        ? html`<h4>Quantity</h4>
            <div class="form-grid">
              <label>How many<input type="number" min="0" step="any" .value=${String(draft._qty)} @input=${set("_qty")} /></label>
              <label>Expires<input type="date" .value=${draft._expires || ""} @input=${set("_expires")} /></label>
            </div>`
        : !draft.linked_entity
          ? html`<h4>Batches</h4>
              <div class="batches">
                ${draft.batches.map((b, idx) => html`${b.label ? html`<div class="muted small batch-label"><ha-icon class="tiny" icon="mdi:barcode"></ha-icon> ${b.label}${this._perPackText(b.provides) ? ` · ${this._perPackText(b.provides)} per pack` : ""}</div>` : nothing}<div class="row gap">
                    <input type="number" min="0" step="any" .value=${String(b.qty)} @input=${(e) => { b.qty = Number(e.target.value); this.requestUpdate(); }} />
                    <input type="date" .value=${b.expires || ""} @input=${(e) => { b.expires = e.target.value || null; this.requestUpdate(); }} />
                    ${b.expires && b.expires < this._r.today ? html`<span class="chip bad">Expired</span>` : nothing}
                    <button class="icon" @click=${() => { draft.batches.splice(idx, 1); this.requestUpdate(); }}><ha-icon icon="mdi:delete"></ha-icon></button>
                  </div>`)}
                <button class="text" @click=${() => { draft.batches.push({ qty: 1, expires: draft.shelf_days ? this._addDays(draft.shelf_days) : null }); this.requestUpdate(); }}>
                  <ha-icon icon="mdi:plus"></ha-icon>Add batch</button>
              </div>`
          : nothing}

      ${!d.isNew ? this._rememberedBarcodes(draft) : nothing}

      <details>
        <summary>More options</summary>
        <div class="form-grid">
          <label>Check every (days)<input type="number" min="0" .value=${draft.check_days ?? ""} @input=${set("check_days")} placeholder="e.g. 90 to recharge" /></label>
          <label>Shelf life (days)<input type="number" min="0" .value=${draft.shelf_days ?? ""} @input=${set("shelf_days")} placeholder="auto expiry on +1" /></label>
          <label class="span2">Quantity from a Home Assistant entity
            <input list="rd-entities" .value=${draft.linked_entity || ""} @input=${set("linked_entity")} placeholder="sensor.water_tank_level" />
            <datalist id="rd-entities">${sensors.map((e) => html`<option value=${e}></option>`)}</datalist>
          </label>
          ${draft.linked_entity
            ? html`<label>Multiply entity value by<input type="number" step="any" .value=${String(draft.linked_factor ?? 1)} @input=${set("linked_factor")} /></label>
                <p class="muted small span2">Current value: ${this.hass.states[draft.linked_entity]?.state ?? "unknown"}.
                  Heating oil needs mains power to burn, so don't count it as outage heat.</p>`
            : nothing}
          <label class="span2">Notes<textarea .value=${draft.notes || ""} @input=${set("notes")}></textarea></label>
        </div>
      </details>

      <div class="dialog-actions">
        ${!d.isNew ? html`<button class="danger-text" @click=${() => this._confirm(`Delete ${draft.name}?`, async () => { await this._apply("item.delete", { id: draft.id }, "Deleted"); this._dialog = null; })}>Delete</button>` : nothing}
        ${!d.isNew && draft.check_days ? html`<button @click=${async () => { await this._apply("item.check", { id: draft.id }, "Marked checked"); this._dialog = null; }}>Mark checked</button>` : nothing}
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" ?disabled=${!draft.name} @click=${() => this._saveItem(d)}>Save</button>
      </div>
    `;
  }

  // ------------------------------------------------------------------ who eats what

  // People/pets an item could feed, from what it counts towards (mirrors engine.consumers_for)
  _consumersForItem(item) {
    const h = this._s.household;
    const p = item.provides || {};
    const people = p.kcal || p.water_l ? h.people.map((x) => ({ ...x, kind: "person" })) : [];
    const pets = p.water_l || p.pet_food_g ? h.pets.map((x) => ({ ...x, kind: "pet" })) : [];
    return [...people, ...pets];
  }

  // Mirrors engine.eligible(): selective eaters only count food ticked for them
  _eats(c, item) {
    const only = item.only_for || [];
    if (only.length) return only.includes(c.id);
    if ((item.not_for || []).includes(c.id)) return false;
    if (c.kind === "person" && c.selective && item.provides?.kcal) return (item.also_for || []).includes(c.id);
    return true;
  }

  _toggleEater(draft, c) {
    const flip = (key) => {
      const list = (draft[key] ??= []);
      const i = list.indexOf(c.id);
      if (i >= 0) list.splice(i, 1);
      else list.push(c.id);
    };
    if (draft._only) flip("only_for");
    else if (c.kind === "person" && c.selective && draft.provides?.kcal) flip("also_for");
    else flip("not_for");
    this.requestUpdate();
  }

  _whoEats(draft) {
    const consumers = this._consumersForItem(draft);
    if (!consumers.length) return nothing;
    const on = (c) => (draft._only ? (draft.only_for || []).includes(c.id) : this._eats(c, draft));
    let hint;
    if (draft._only) {
      const n = consumers.filter(on).map((c) => c.name);
      hint = n.length ? `Only counts towards ${joinNames(n)}'s supply.` : "Pick who it's for.";
    } else {
      const off = consumers.filter((c) => !on(c));
      const selective = off.filter((c) => c.selective && draft.provides?.kcal && !(draft.not_for || []).includes(c.id));
      hint = off.length ? `Won't count for ${joinNames(off.map((c) => c.name))}.` : "Counts for everyone.";
      if (selective.length) {
        hint += ` ${joinNames(selective.map((c) => c.name))} ${selective.length > 1 ? "are selective eaters" : "is a selective eater"} - tick to include.`;
      }
    }
    return html`
      <h4>Who eats this?</h4>
      <div class="row wrap gap">
        <div class="seg">
          <button class=${draft._only ? "seg-btn" : "seg-btn active"} @click=${() => { draft._only = false; draft.only_for = []; this.requestUpdate(); }}>Everyone</button>
          <button class=${draft._only ? "seg-btn active" : "seg-btn"} @click=${() => { draft._only = true; this.requestUpdate(); }}>Only for…</button>
        </div>
        <div class="chips">
          ${consumers.map((c) => html`<button class=${on(c) ? "chip-btn active" : "chip-btn"} @click=${() => this._toggleEater(draft, c)}>
              <ha-icon icon=${on(c) ? "mdi:check" : c.kind === "pet" ? "mdi:paw" : "mdi:account-outline"}></ha-icon>${c.name}</button>`)}
        </div>
      </div>
      <p class="muted small">${hint}</p>`;
  }

  // Short label for the stock list - only what was set explicitly
  _eatersBadge(item) {
    const all = [...this._s.household.people, ...this._s.household.pets];
    const names = (ids) => joinNames(ids.map((id) => all.find((c) => c.id === id)?.name || "someone removed"));
    if (item.only_for?.length) return `Only ${names(item.only_for)}`;
    const bits = [];
    if (item.not_for?.length) bits.push(`Not ${names(item.not_for)}`);
    if (item.also_for?.length) bits.push(`Incl. ${names(item.also_for)}`);
    return bits.join(" · ");
  }

  // Food a (selective) person will eat, for the printed plan and outage routine
  _eatsList(person) {
    const c = { ...person, kind: "person" };
    return this._s.items.filter((i) => i.provides?.kcal && this._eats(c, i)).map((i) => i.name);
  }

  _groupPresets() {
    const out = {};
    for (const p of this._meta.presets) (out[p.category] ??= []).push(p);
    return out;
  }

  _reqName(key) {
    return this._r.requirements.find((r) => r.key === key)?.name || key;
  }

  async _saveItem(d) {
    const draft = clone(d.draft);
    if (d.isNew && !draft.linked_entity && Number(draft._qty) > 0) {
      draft.batches = [{ qty: Number(draft._qty), expires: draft._expires || null }];
    }
    if (!draft._only) draft.only_for = [];
    delete draft._only;
    delete draft._qty;
    delete draft._expires;
    await this._apply("item.save", draft, d.isNew ? `Added ${draft.name}` : "Saved");
    this._dialog = null;
  }

  // ------------------------------------------------------------------ scanning

  _itemTotals(item) {
    const totals = {};
    for (const b of item.batches || []) {
      if (b.expires && b.expires < this._r.today) continue;
      const keys = new Set([...Object.keys(item.provides || {}), ...Object.keys(b.provides || {})]);
      for (const k of keys) {
        const per = b.provides && k in b.provides ? b.provides[k] : (item.provides || {})[k] || 0;
        totals[k] = (totals[k] || 0) + Number(b.qty) * per;
      }
    }
    return totals;
  }

  _perPackText(provides) {
    return Object.entries(provides || {})
      .filter(([k]) => !k.startsWith("staple:"))
      .map(([k, v]) => `${fmt(v)} ${this._unitFor(k)}`)
      .join(" · ");
  }

  _openScan() {
    this._scanLog = [];
    this._focusScan = true;
    this._dialog = { type: "scan", mode: "add", camera: false };
  }

  _closeDialog() {
    if (this._dialog?.type === "scan") this._releaseScanner();
    this._dialog = null;
  }

  _releaseScanner() {
    if (this._extRestore) {
      try {
        this.hass.auth.external.fireMessage({ type: "bar_code/close" });
      } catch (err) {
        /* app already closed it */
      }
      this._extRestore();
    }
    this._stopCamera();
  }

  _scanDialog(d) {
    const ext = this.hass.auth?.external;
    const appScanner = !!ext?.config?.hasBarCodeScanner;
    const camera = !appScanner && "BarcodeDetector" in window && window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;
    const toSort = this._r.to_sort?.length || 0;
    const setMode = (mode) => { d.mode = mode; this.requestUpdate(); };
    return html`
      <h2>Scan to stock</h2>
      <div class="row wrap gap">
        <div class="seg">
          <button class=${d.mode === "add" ? "seg-btn active" : "seg-btn"} @click=${() => setMode("add")}>Add</button>
          <button class=${d.mode === "use" ? "seg-btn active" : "seg-btn"} @click=${() => setMode("use")}>Use</button>
        </div>
        <span class="grow"></span>
        ${appScanner ? html`<button class="primary" @click=${() => this._openAppScanner(d)}><ha-icon icon="mdi:barcode-scan"></ha-icon>Open scanner</button>` : nothing}
        ${camera ? html`<button class="primary" @click=${() => this._toggleCamera(d)}><ha-icon icon="mdi:camera"></ha-icon>${d.camera ? "Stop camera" : "Camera"}</button>` : nothing}
      </div>
      ${d.camera ? html`<video id="rd-video" class="scan-video" playsinline muted></video>` : nothing}
      <form class="row gap add-row" @submit=${(e) => {
        e.preventDefault();
        const input = e.target.querySelector("input");
        const value = input.value;
        input.value = "";
        if (value.trim()) this._scan(d, value, "typed");
      }}>
        <input id="rd-barcode" class="grow" inputmode="numeric" autocomplete="off" placeholder="Type a barcode, or scan with a USB scanner" />
        <button type="submit">Enter</button>
      </form>
      <p class="muted small">${d.mode === "add"
        ? "Products you've sorted go straight into stock. New ones wait in To sort, so keep scanning."
        : "Takes one pack out of stock: that product's oldest first."}</p>
      <ul class="scanlog">${(this._scanLog || []).map((line) => html`<li class=${line.status}>
          <ha-icon icon=${line.icon}></ha-icon><span class="grow">${line.text}</span>
          ${line.undo ? html`<button class="text" @click=${() => this._undoScan(line)}>Undo</button>` : nothing}
        </li>`)}</ul>
      <div class="dialog-actions">
        ${toSort ? html`<button @click=${() => { this._closeDialog(); this._go("stock"); }}><ha-icon icon="mdi:tray-full"></ha-icon>To sort (${toSort})</button>` : nothing}
        <span class="grow"></span>
        <button class="primary" @click=${() => this._closeDialog()}>Done</button>
      </div>`;
  }

  async _scan(d, raw, source) {
    const barcode = String(raw || "").replace(/[\s-]/g, "");
    if (!/^\d{6,14}$/.test(barcode)) {
      return this._logScan({ status: "bad", icon: "mdi:alert-circle", text: `Not a product barcode: ${String(raw).slice(0, 40)}` });
    }
    // Cameras and the app can read the same code several times in a row
    const now = Date.now();
    if (source !== "typed" && this._lastScan?.code === barcode && now - this._lastScan.at < 2000) return null;
    this._lastScan = { code: barcode, at: now };
    try {
      const res = await this.hass.callWS({ type: "readiness/apply", op: "barcode.scan", data: { barcode, mode: d.mode } });
      navigator.vibrate?.(40);
      return this._logScan(this._scanLine(res));
    } catch (err) {
      return this._logScan({ status: "bad", icon: "mdi:alert-circle", text: err.message || String(err) });
    }
  }

  _logScan(line) {
    this._scanLog = [line, ...(this._scanLog || [])].slice(0, 40);
    return line;
  }

  _scanLine(res) {
    const lines = {
      added: ["ok", "mdi:plus-circle", `+1 ${res.item_name} (${res.label}): ${fmt(res.packs)} in stock`],
      used: ["ok", "mdi:minus-circle", `-1 ${res.item_name} (${res.label}): ${fmt(res.packs)} left`],
      queued: ["warn", "mdi:tray-arrow-down", `New: ${res.label}, added to To sort${res.count > 1 ? ` (×${res.count})` : ""}`],
      unknown: ["warn", "mdi:help-circle", `Not sorted yet: ${res.label}, added to To sort`],
      ignored: ["", "mdi:eye-off", `Ignored: ${res.label}`],
      not_in_stock: ["bad", "mdi:alert-circle", `${res.item_name}: none left to use`],
    };
    const [status, icon, text] = lines[res.result] || ["", "mdi:information", res.result];
    return { status, icon, text, res, undo: ["added", "used", "queued"].includes(res.result) };
  }

  async _undoScan(line) {
    await this._apply("barcode.unscan", { ...line.res });
    line.undo = false;
    line.status = "";
    line.text = `Undone: ${line.text}`;
    this.requestUpdate();
  }

  // The Home Assistant app's own scanner stays open between scans; results
  // arrive on its external bus, which is wrapped only while scanning.
  _openAppScanner(d) {
    const ext = this.hass.auth.external;
    if (!this._extRestore) {
      const hadOwn = Object.prototype.hasOwnProperty.call(ext, "receiveMessage");
      const original = ext.receiveMessage;
      ext.receiveMessage = (msg) => {
        if (msg?.type === "command" && typeof msg.command === "string" && msg.command.startsWith("bar_code/")) {
          this._onAppScanner(d, msg);
        }
        return original.call(ext, msg);
      };
      this._extRestore = () => {
        if (hadOwn) ext.receiveMessage = original;
        else delete ext.receiveMessage;
        this._extRestore = null;
      };
    }
    ext.fireMessage({
      type: "bar_code/scan",
      payload: {
        title: d.mode === "use" ? "Scan to use" : "Scan to add to stock",
        description: "Scan products one after another, then close the scanner.",
        alternative_option_label: "Type a barcode",
      },
    });
  }

  async _onAppScanner(d, msg) {
    const ext = this.hass.auth.external;
    if (msg.command === "bar_code/scan_result") {
      const line = await this._scan(d, msg.payload?.rawValue, "app");
      if (line) ext.fireMessage({ type: "bar_code/notify", payload: { message: line.text } });
    } else if (msg.command === "bar_code/aborted") {
      this._extRestore?.();
      if (msg.payload?.reason === "alternative_options") this._focusScan = true;
      this.requestUpdate();
    }
  }

  async _toggleCamera(d) {
    if (d.camera) {
      this._stopCamera();
      d.camera = false;
      this.requestUpdate();
      return;
    }
    d.camera = true;
    this.requestUpdate();
    await this.updateComplete;
    const video = this.renderRoot.querySelector("#rd-video");
    try {
      this._stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      video.srcObject = this._stream;
      await video.play();
      const detector = new window.BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e"] });
      this._cameraTimer = setInterval(async () => {
        try {
          const codes = await detector.detect(video);
          if (codes.length) this._scan(d, codes[0].rawValue, "camera");
        } catch (err) {
          /* frame not ready */
        }
      }, 350);
    } catch (err) {
      this._notify(`Camera unavailable: ${err.message || err}`);
      this._stopCamera();
      d.camera = false;
      this.requestUpdate();
    }
  }

  _stopCamera() {
    clearInterval(this._cameraTimer);
    this._cameraTimer = null;
    this._stream?.getTracks().forEach((t) => t.stop());
    this._stream = null;
  }

  // ------------------------------------------------------------------ to sort

  _renderToSort() {
    const list = this._r.to_sort || [];
    if (!list.length) return nothing;
    return html`<div class="card tosort">
      <h3><ha-icon icon="mdi:tray-full"></ha-icon> To sort (${list.length})</h3>
      <p class="muted small">Products scanned for the first time. Sort each one once and it goes straight in next time.
        Product details come from <a href="https://world.openfoodfacts.org" target="_blank" rel="noreferrer">Open Food Facts</a>,
        shared under the Open Database Licence.</p>
      ${list.map((e) => this._toSortRow(e))}
    </div>`;
  }

  _toSortRow(e) {
    const s = e.suggestion;
    const target = e.target_item_name || s?.generic_name;
    const perPack = s ? this._perPackText(s.per_pack) : "";
    const status = {
      pending: "Looking it up…",
      not_found: "Not in Open Food Facts - sort it by hand",
    }[e.lookup];
    return html`<div class="sort-row">
      ${e.product?.image
        ? html`<img class="thumb" src=${e.product.image} alt="" loading="lazy" referrerpolicy="no-referrer" />`
        : html`<div class="thumb"><ha-icon icon="mdi:barcode"></ha-icon></div>`}
      <div class="grow sort-main">
        <div class="item-name">${e.label}${e.count > 1 ? html` <b>×${e.count}</b>` : nothing}</div>
        <div class="muted small">
          ${status || nothing}
          ${e.lookup === "error"
            ? html`Couldn't reach Open Food Facts <button class="text" @click=${() => this._apply("barcode.retry", { barcode: e.barcode })}>Retry</button>`
            : nothing}
          ${s
            ? html`${s.chilled ? html`<span class="warn-text">Chilled, won't keep in a power cut.</span> ` : nothing}${s.frozen ? "Frozen, eat first in a power cut. " : ""}Suggested: <b>${target}</b>${perPack ? ` · ${perPack} a pack` : ""}${s.needs_size ? html` · <span class="warn-text">check pack size</span>` : nothing}`
            : nothing}
        </div>
      </div>
      <div class="sort-actions">
        ${s && s.action === "add"
          ? html`<button class="primary" @click=${() => this._acceptSuggestion(e)}><ha-icon icon="mdi:check"></ha-icon>${target}</button>`
          : nothing}
        <button @click=${() => this._openAssign(e)}>${s && s.action === "add" ? "Change" : "Sort"}</button>
        <button class="text" @click=${() => this._apply("barcode.assign", { barcode: e.barcode, ignore: true }, "Ignored: it won't be counted")}>Ignore</button>
      </div>
    </div>`;
  }

  async _acceptSuggestion(e) {
    const s = e.suggestion;
    const target = e.target_item_id && this._s.items.find((i) => i.id === e.target_item_id);
    // No calories known and nothing to fall back on: ask rather than count it as zero
    if (s.needs_kcal && !target?.provides?.kcal) return this._openAssign(e);
    const data = { barcode: e.barcode, provides: s.per_pack, generic: s.generic };
    if (target) data.item_id = target.id;
    else data.new_item = { generic: s.generic };
    await this._apply("barcode.assign", data, `Sorted into ${target?.name || s.generic_name}`);
  }

  _assignKey(draft) {
    if (draft.target.startsWith("new:")) {
      const key = draft.target.slice(4);
      if (key === "custom") return { water: "water_l", pet: "pet_food_g" }[draft.category] || "kcal";
      return this._meta.generic_foods.find((f) => f.key === key)?.provides || "kcal";
    }
    const item = this._s.items.find((i) => i.id === draft.target);
    const p = item?.provides || {};
    if (p.water_l || item?.category === "water") return "water_l";
    if (p.pet_food_g || item?.category === "pet") return "pet_food_g";
    return "kcal";
  }

  _openAssign(e) {
    const s = e.suggestion;
    const target = e.target_item_id || (s ? `new:${s.generic}` : "new:custom");
    const draft = { target, label: e.label, category: "food", newName: "", value: "" };
    draft.value = s?.per_pack?.[this._assignKey(draft)] ?? "";
    this._dialog = { type: "assign", entry: e, draft };
  }

  _assignDialog(d) {
    const { entry: e, draft } = d;
    const s = e.suggestion;
    const key = this._assignKey(draft);
    const unit = { kcal: "kcal", water_l: "L of water", pet_food_g: "g of pet food" }[key];
    const byCat = {};
    for (const it of this._s.items) (byCat[it.category] ??= []).push(it);
    const retarget = (value) => {
      draft.target = value;
      const k = this._assignKey(draft);
      if (s?.per_pack?.[k] !== undefined) draft.value = s.per_pack[k];
      else if (!value.startsWith("new:")) draft.value = this._s.items.find((i) => i.id === value)?.provides?.[k] ?? "";
      this.requestUpdate();
    };
    const p = e.product;
    return html`
      <h2>Sort: ${e.label}</h2>
      <div class="row gap">
        ${p?.image ? html`<img class="thumb big-thumb" src=${p.image} alt="" referrerpolicy="no-referrer" />` : nothing}
        <p class="muted small grow">
          ${e.count} scanned · barcode ${e.barcode}
          ${p?.quantity ? html`<br />Pack: ${p.quantity}` : nothing}
          ${p?.kcal_100 !== null && p?.kcal_100 !== undefined ? html`<br />${fmt(p.kcal_100)} kcal per 100 g` : nothing}
        </p>
      </div>
      <div class="form-grid">
        <label class="span2">Goes into
          <select @change=${(ev) => retarget(ev.target.value)}>
            <optgroup label="A new item">
              ${this._meta.generic_foods.map((f) => html`<option value=${`new:${f.key}`} ?selected=${draft.target === `new:${f.key}`}>${f.name}</option>`)}
              <option value="new:custom" ?selected=${draft.target === "new:custom"}>Something else…</option>
            </optgroup>
            ${Object.entries(byCat).map(([cat, rows]) => html`<optgroup label=${this._meta.categories[cat]?.label || cat}>
              ${rows.map((it) => html`<option value=${it.id} ?selected=${draft.target === it.id}>${it.name}</option>`)}</optgroup>`)}
          </select></label>
        ${draft.target === "new:custom"
          ? html`<label>Name<input .value=${draft.newName} placeholder=${e.label} @input=${(ev) => { draft.newName = ev.target.value; }} /></label>
              <label>Category
                <select @change=${(ev) => { draft.category = ev.target.value; this.requestUpdate(); }}>
                  ${Object.entries(this._meta.categories).map(([id, c]) => html`<option value=${id} ?selected=${draft.category === id}>${c.label}</option>`)}
                </select></label>`
          : nothing}
        <label>One pack gives (${unit})
          <input type="number" min="0" step="any" .value=${String(draft.value)} @input=${(ev) => { draft.value = ev.target.value; }} /></label>
        <label>Label<input .value=${draft.label} @input=${(ev) => { draft.label = ev.target.value; }} /></label>
      </div>
      ${s?.needs_size ? html`<p class="small warn-text">Open Food Facts doesn't say how big this pack is, so this assumes a typical size. Check it against the packet.</p>` : nothing}
      ${e.lookup === "not_found" ? html`<p class="muted small">Not in Open Food Facts. You can add it there so it's recognised for everyone:
          <a href=${`https://world.openfoodfacts.org/cgi/product.pl?code=${e.barcode}`} target="_blank" rel="noreferrer">add product</a>.</p>` : nothing}
      <div class="dialog-actions">
        <button class="danger-text" @click=${async () => { await this._apply("barcode.assign", { barcode: e.barcode, ignore: true }, "Ignored"); this._dialog = null; }}>Ignore</button>
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" @click=${() => this._saveAssign(d, key)}>${e.count ? `Sort and add ${e.count}` : "Sort"}</button>
      </div>`;
  }

  async _saveAssign(d, key) {
    const { entry: e, draft } = d;
    const value = Number(draft.value);
    const data = { barcode: e.barcode, label: draft.label, provides: value > 0 ? { [key]: value } : {} };
    if (draft.target.startsWith("new:")) {
      const generic = draft.target.slice(4);
      if (generic === "custom") data.new_item = { name: draft.newName || e.label, category: draft.category };
      else data.new_item = { generic };
      if (generic !== "custom") data.generic = generic;
    } else {
      data.item_id = draft.target;
    }
    await this._apply("barcode.assign", data, "Sorted - next time it goes straight in");
    this._dialog = null;
  }

  _rememberedBarcodes(item) {
    const known = Object.entries(this._s.barcodes?.known || {}).filter(([, k]) => k.item_id === item.id);
    if (!known.length) return nothing;
    return html`<h4>Scanned products</h4>
      <div class="batches">
        ${known.map(([code, k]) => html`<div class="row gap">
          <ha-icon class="tiny" icon="mdi:barcode"></ha-icon>
          <span class="grow small">${k.label}${this._perPackText(k.provides) ? html` <span class="muted">· ${this._perPackText(k.provides)} a pack</span>` : nothing}</span>
          <button class="text" title="Scanning it again will put it back in To sort"
            @click=${() => this._apply("barcode.forget", { barcode: code }, "Forgotten")}>Forget</button>
        </div>`)}
      </div>`;
  }

  // ------------------------------------------------------------------ kits

  _renderKits() {
    const kits = this._s.kits;
    return html`
      <div class="row wrap gap">
        <p class="muted grow">Grab bags for leaving in a hurry, a hospital bag, pet bags and a boot kit for getting stuck on the road.
          Seasonal items only count in their months.</p>
        <button class="primary" @click=${() => this._openKitDialog()}><ha-icon icon="mdi:plus"></ha-icon>New kit</button>
      </div>
      ${kits.length
        ? kits.map((k) => this._kitCard(k))
        : html`<div class="card empty-small">
            <p>Suggested: one grab bag per person, one per pet, a hospital bag and a car boot kit.</p>
            <button class="primary" @click=${() => this._quickKits()}><ha-icon icon="mdi:auto-fix"></ha-icon>Create the suggested set</button>
          </div>`}
    `;
  }

  async _quickKits() {
    const h = this._s.household;
    const jobs = [
      ...h.people.map((p) => ({ template: "grab_bag", name: `${p.name}'s grab bag`, owner_id: p.id })),
      ...h.pets.map((p) => ({ template: "pet", name: `${p.name}'s bag`, owner_id: p.id })),
      { template: "medical", name: "Hospital bag" },
      { template: "car", name: "Car boot kit", seats: 5 },
    ];
    for (const j of jobs) await this._apply("kit.create", j);
    this._notify(`Created ${jobs.length} kits`);
  }

  _kitCard(kit) {
    const kr = this._r.kits.find((k) => k.id === kit.id) || {};
    const open = this._openKit === kit.id;
    const month = new Date().getMonth() + 1;
    const status = kr.ready_pct === 100 ? "ok" : kr.ready_pct >= 50 ? "warn" : "bad";
    return html`<div class="card kit ${open ? "open" : ""}">
      <div class="kit-head" @click=${() => (this._openKit = open ? null : kit.id)}>
        <ha-icon icon=${kit.icon || "mdi:bag-checked"}></ha-icon>
        <div class="grow">
          <div class="item-name">${kit.name}</div>
          <div class="muted small">
            ${kit.last_checked ? `Checked ${kit.last_checked}` : "Never checked"}
            · next ${kr.next_check}${kit.seats ? ` · ${kit.seats} seats` : ""}
          </div>
        </div>
        ${kr.check_due ? html`<span class="chip warn">Check due</span>` : nothing}
        ${this._bar((kr.ready_pct || 0) / 100, status, `${kr.ready_pct ?? 0}%`)}
        <ha-icon icon=${open ? "mdi:chevron-up" : "mdi:chevron-down"}></ha-icon>
      </div>
      ${open
        ? html`<div class="kit-body">
            ${kit.items.map((it) => {
              const inSeason = !it.months || it.months.includes(month);
              const qty = (it.qty || 1) * (it.per_seat ? kit.seats || 1 : 1);
              const expired = it.expires && it.expires < this._r.today;
              return html`<div class="check-row ${inSeason ? "" : "off"}">
                <label class="check">
                  <input type="checkbox" .checked=${!!it.packed && !expired} ?disabled=${!inSeason}
                    @change=${(e) => this._apply("kit.item", { kit_id: kit.id, item_id: it.id, packed: e.target.checked })} />
                  <span>${it.name}${qty > 1 ? html` <b>×${qty}</b>` : nothing}</span>
                </label>
                ${it.months ? html`<span class="chip ${inSeason ? "" : "muted"}" title="Seasonal">${inSeason ? "Seasonal" : "Off season"}</span>` : nothing}
                ${it.track_expiry || it.expires
                  ? html`<input class="date ${expired ? "bad" : ""}" type="date" .value=${it.expires || ""} title="Expiry"
                      @change=${(e) => this._apply("kit.item", { kit_id: kit.id, item_id: it.id, expires: e.target.value || null })} />`
                  : nothing}
                <button class="icon subtle" title="Remove" @click=${() => this._apply("kit.item_delete", { kit_id: kit.id, item_id: it.id })}><ha-icon icon="mdi:close"></ha-icon></button>
              </div>`;
            })}
            <form class="row gap add-row" @submit=${(e) => { e.preventDefault(); const inp = e.target.querySelector("input"); if (inp.value.trim()) { this._apply("kit.item", { kit_id: kit.id, name: inp.value.trim() }); inp.value = ""; } }}>
              <input class="grow" placeholder="Add an item…" />
              <button type="submit"><ha-icon icon="mdi:plus"></ha-icon>Add</button>
            </form>
            <div class="dialog-actions">
              <button class="danger-text" @click=${() => this._confirm(`Delete ${kit.name}?`, () => this._apply("kit.delete", { id: kit.id }, "Kit deleted"))}>Delete kit</button>
              <button @click=${() => this._openKitDialog(kit)}>Edit</button>
              <span class="grow"></span>
              <button class="primary" @click=${() => this._apply("kit.check", { id: kit.id }, `${kit.name} checked`)}><ha-icon icon="mdi:clipboard-check"></ha-icon>Mark checked</button>
            </div>
          </div>`
        : nothing}
    </div>`;
  }

  _openKitDialog(kit) {
    this._dialog = kit
      ? { type: "kit", isNew: false, draft: { id: kit.id, name: kit.name, seats: kit.seats, check_days: kit.check_days, owner_id: kit.owner_id, type: kit.type } }
      : { type: "kit", isNew: true, draft: { template: "grab_bag", name: "", seats: 5, owner_id: "" } };
  }

  _kitDialog(d) {
    const draft = d.draft;
    const owners = [...this._s.household.people, ...this._s.household.pets];
    const tpl = d.isNew ? draft.template : draft.type;
    const set = (k, num) => (e) => { draft[k] = num ? Number(e.target.value) : e.target.value; this.requestUpdate(); };
    return html`
      <h2>${d.isNew ? "New kit" : `Edit ${draft.name}`}</h2>
      <div class="form-grid">
        ${d.isNew
          ? html`<label class="span2">Type
              <select @change=${set("template")}>
                ${Object.entries(this._meta.kit_templates).map(([id, t]) => html`<option value=${id} ?selected=${draft.template === id}>${t.label}</option>`)}
              </select></label>`
          : nothing}
        <label class="span2">Name<input .value=${draft.name || ""} @input=${set("name")} placeholder=${this._meta.kit_templates[tpl]?.label || ""} /></label>
        ${tpl !== "car" && tpl !== "custom"
          ? html`<label>For
              <select @change=${set("owner_id")}>
                <option value="">Whole household</option>
                ${owners.map((o) => html`<option value=${o.id} ?selected=${draft.owner_id === o.id}>${o.name}</option>`)}
              </select></label>`
          : nothing}
        ${tpl === "car" ? html`<label>Seats<input type="number" min="1" max="9" .value=${String(draft.seats || 5)} @input=${set("seats", true)} /></label>` : nothing}
        ${!d.isNew ? html`<label>Check every (days)<input type="number" min="7" .value=${String(draft.check_days || 90)} @input=${set("check_days", true)} /></label>` : nothing}
      </div>
      <div class="dialog-actions">
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" @click=${async () => {
          if (d.isNew) {
            const res = await this._apply("kit.create", { ...draft, owner_id: draft.owner_id || null }, "Kit created");
            this._openKit = res?.id;
          } else {
            await this._apply("kit.save", { ...draft, owner_id: draft.owner_id || null }, "Saved");
          }
          this._dialog = null;
        }}>${d.isNew ? "Create" : "Save"}</button>
      </div>`;
  }

  // ------------------------------------------------------------------ household

  _renderHousehold() {
    if (!this._draft) this._resetDraft();
    const h = this._draft.household;
    const m = this._meta;
    const dirty = () => { this._draft.dirty = true; this.requestUpdate(); };
    const selected = h.profile === "strictest" ? m.profile_details : m.profile_details.filter((p) => p.id === h.profile);

    return html`
      ${this._draft.dirty
        ? html`<div class="savebar">
            <span class="grow">Unsaved changes</span>
            <button @click=${() => this._resetDraft()}>Discard</button>
            <button class="primary" @click=${() => this._saveHousehold()}>Save</button>
          </div>`
        : nothing}

      <div class="card">
        <h3>Target</h3>
        <div class="form-grid">
          <label>Days to be self-sufficient
            <input type="number" min="1" max="90" .value=${String(h.target_days)} @input=${(e) => { h.target_days = Number(e.target.value); dirty(); }} /></label>
          <label>Guidance
            <select @change=${(e) => { h.profile = e.target.value; dirty(); }}>
              ${m.profiles.map((p) => html`<option value=${p.id} ?selected=${h.profile === p.id}>${p.name} · ${p.days} days</option>`)}
            </select></label>
        </div>
        <details class="sources">
          <summary>Where the numbers come from</summary>
          <ul>
            ${selected.map((p) => html`<li><b>${p.name}</b> - ${p.days} days
                <ul>${p.sources.map((s) => html`<li><a href=${s.url} target="_blank" rel="noreferrer">${s.title}</a></li>`)}</ul></li>`)}
          </ul>
          ${Object.values(m.notes).map((n) => html`<p class="muted small">${n}</p>`)}
        </details>
      </div>

      <div class="card">
        <div class="row"><h3 class="grow">People</h3>
          <button @click=${() => { h.people.push({ name: "", age_band: "adult", meds: [] }); dirty(); }}><ha-icon icon="mdi:account-plus"></ha-icon>Add person</button></div>
        ${h.people.length ? nothing : html`<p class="muted">Add everyone who lives with you.</p>`}
        ${h.people.map((p, i) => html`<div class="person">
            <div class="form-grid three">
              <label>Name<input .value=${p.name} @input=${(e) => { p.name = e.target.value; dirty(); }} /></label>
              <label>Age
                <select @change=${(e) => { p.age_band = e.target.value; dirty(); }}>
                  ${Object.entries(m.age_bands).map(([id, b]) => html`<option value=${id} ?selected=${p.age_band === id}>${b.label}</option>`)}
                </select></label>
              <label>kcal/day <span class="muted">(default ${m.age_bands[p.age_band]?.kcal})</span>
                <input type="number" min="0" .value=${p.kcal ?? ""} placeholder="auto" @input=${(e) => { p.kcal = e.target.value ? Number(e.target.value) : null; dirty(); }} /></label>
              <label>Mobile<input type="tel" .value=${p.phone || ""} @input=${(e) => { p.phone = e.target.value; dirty(); }} /></label>
              <label>Other number <span class="muted">(e.g. data SIM)</span><input type="tel" .value=${p.alt_phone || ""} @input=${(e) => { p.alt_phone = e.target.value; dirty(); }} /></label>
            </div>
            <div class="row wrap gap person-opts">
              <label class="check inline-check">
                <input type="checkbox" .checked=${!!p.selective} @change=${(e) => { p.selective = e.target.checked; dirty(); }} />
                <span>Selective eater <span class="muted small">- only food ticked for ${p.name || "them"} counts</span></span>
              </label>
              <label class="check inline-check">
                <input type="checkbox" .checked=${this._needsCollecting(p)} @change=${(e) => { p.needs_collecting = e.target.checked; dirty(); }} />
                <span>Needs collecting <span class="muted small">- from school or a carer; gets a child's card</span></span>
              </label>
              <span class="grow"></span>
              ${this._coverageChips(p, [["kcal", "Food", "mdi:food-variant"], ["water_l", "Water", "mdi:water"]])}
            </div>
            ${this._staplesEditor(p, dirty)}
            ${this._medsEditor(p, dirty)}
            <div class="row"><span class="grow"></span>
              <button class="danger-text" @click=${() => { h.people.splice(i, 1); dirty(); }}>Remove ${p.name || "person"}</button></div>
          </div>`)}
      </div>

      <div class="card">
        <div class="row"><h3 class="grow">Pets</h3>
          <button @click=${() => { h.pets.push({ name: "", species: "dog", weight_kg: 10, meds: [] }); dirty(); }}><ha-icon icon="mdi:paw"></ha-icon>Add pet</button></div>
        ${h.pets.map((p, i) => {
          const sp = m.pet_species[p.species] || m.pet_species.other;
          return html`<div class="person">
            <div class="form-grid four">
              <label>Name<input .value=${p.name} @input=${(e) => { p.name = e.target.value; dirty(); }} /></label>
              <label>Species
                <select @change=${(e) => { p.species = e.target.value; dirty(); }}>
                  ${Object.entries(m.pet_species).map(([id, s]) => html`<option value=${id} ?selected=${p.species === id}>${s.label}</option>`)}
                </select></label>
              <label>Weight (kg)<input type="number" min="0" step="0.1" .value=${String(p.weight_kg ?? "")} @input=${(e) => { p.weight_kg = Number(e.target.value); dirty(); }} /></label>
              <label>Food g/day <span class="muted">(≈${fmt((p.weight_kg || 0) * sp.food_g_per_kg_day, 0)})</span>
                <input type="number" min="0" .value=${p.food_g_per_day ?? ""} placeholder="auto" @input=${(e) => { p.food_g_per_day = e.target.value ? Number(e.target.value) : null; dirty(); }} /></label>
              <label>Water L/day <span class="muted">(≈${fmt((p.weight_kg || 0) * sp.water_l_per_kg_day, 2)})</span>
                <input type="number" min="0" step="0.05" .value=${p.water_l_per_day ?? ""} placeholder="auto" @input=${(e) => { p.water_l_per_day = e.target.value ? Number(e.target.value) : null; dirty(); }} /></label>
            </div>
            <div class="row wrap gap person-opts">
              <span class="grow"></span>
              ${this._coverageChips(p, [["pet_food_g", "Food", "mdi:food-drumstick"], ["water_l", "Water", "mdi:water"]])}
            </div>
            ${this._medsEditor(p, dirty)}
            <div class="row"><span class="grow"></span>
              <button class="danger-text" @click=${() => { h.pets.splice(i, 1); dirty(); }}>Remove ${p.name || "pet"}</button></div>
          </div>`;
        })}
      </div>

      <div class="card">
        <div class="row"><h3 class="grow">Essential powered devices</h3>
          <button @click=${() => { h.devices.push({ name: "", wh_per_day: 50 }); dirty(); }}><ha-icon icon="mdi:plus"></ha-icon>Add device</button></div>
        <p class="muted small">Phones and a radio are already counted (${fmt(this._r.requirements.find((r) => r.key === "power_wh")?.daily)} Wh/day in total now).
          Add anything else you'd have to run: a fridge-freezer (~1,000 Wh/day), CPAP, router… Appliances that need a mains socket
          can only run from a power station or a car with V2L, not from power banks or car USB/12 V sockets.</p>
        <div class="chips">
          ${[
            { name: "Broadband (fibre box + router)", wh_per_day: 600, needs: "ac", hint: "keeps the landline and Wi-Fi calling working" },
            { name: "Fridge-freezer", wh_per_day: 1000, needs: "ac", hint: "" },
          ].filter((sug) => !h.devices.some((dv) => dv.name === sug.name)).map((sug) => html`<button class="chip-btn" title=${sug.hint}
            @click=${() => { h.devices.push({ name: sug.name, wh_per_day: sug.wh_per_day, needs: sug.needs }); dirty(); }}>
            <ha-icon icon="mdi:plus"></ha-icon>${sug.name} · ${fmt(sug.wh_per_day)} Wh/day</button>`)}
        </div>
        ${h.devices.map((dv, i) => html`<div class="row wrap gap device-row">
            <input class="grow" placeholder="Device" .value=${dv.name} @input=${(e) => { dv.name = e.target.value; dirty(); }} />
            <input type="number" min="0" .value=${String(dv.wh_per_day)} @input=${(e) => { dv.wh_per_day = Number(e.target.value); dirty(); }} />
            <span class="muted unit">Wh/day</span>
            <select @change=${(e) => { dv.needs = e.target.value; dirty(); }}>
              <option value="ac" ?selected=${(dv.needs || "ac") === "ac"}>Needs a mains socket</option>
              <option value="usb" ?selected=${dv.needs === "usb"}>USB / 12 V is fine</option>
            </select>
            <button class="icon" @click=${() => { h.devices.splice(i, 1); dirty(); }}><ha-icon icon="mdi:delete"></ha-icon></button>
          </div>`)}
      </div>

      <div class="card">
        <div class="row"><h3 class="grow">Cars</h3>
          <button @click=${() => { (h.vehicles ??= []).push({ name: "", battery_entity: "", capacity_kwh: null, reserve_pct: 30, v2l: false }); dirty(); }}>
            <ha-icon icon="mdi:car-electric"></ha-icon>Add car</button></div>
        <p class="muted small">An electric car's battery counts as stored power, but only the charge above what you keep for driving.
          Its USB/12 V sockets only work with the car switched on, and it uses most of the energy itself, so only about 10% reaches
          your devices. A car with V2L or V2H can also run mains appliances, at about 70%.</p>
        ${(h.vehicles || []).map((v, i) => this._vehicleEditor(h, v, i, dirty))}
        <datalist id="rd-pct">${this._sensorsWithUnit(["%"]).map((e) => html`<option value=${e}></option>`)}</datalist>
        <datalist id="rd-km">${this._sensorsWithUnit(["km", "mi"]).map((e) => html`<option value=${e}></option>`)}</datalist>
      </div>

      <div class="card">
        <h3>What you need for ${this._r.target_days} days</h3>
        <div class="req-list">${this._r.requirements.map((r) => this._reqRow(r))}</div>
      </div>
    `;
  }

  _sensorsWithUnit(units) {
    return Object.keys(this.hass.states).filter(
      (e) => e.startsWith("sensor.") && units.includes(this.hass.states[e].attributes.unit_of_measurement)
    );
  }

  _vehicleEditor(h, v, i, dirty) {
    const live = v.id && this._r.vehicles?.find((x) => x.id === v.id);
    const set = (k, num) => (e) => {
      v[k] = num ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value;
      dirty();
    };
    let summary = nothing;
    if (live && live.level === null) {
      summary = html`<p class="small warn-text">No reading from the battery sensor yet, so this car counts as empty.</p>`;
    } else if (live) {
      const when = live.level_at ? new Date(live.level_at).toLocaleString() : "";
      summary = html`<p class="small ${live.stale ? "warn-text" : "muted"}">
        ${live.stale ? html`Car offline - last known ${when}: ` : nothing}
        <b>${fmt(live.level, 0)}%</b>${live.range_km !== null && live.range_km !== undefined ? ` (${fmt(live.range_km, 0)} km)` : ""}
        · ${fmt(live.spare_pct, 0)}% above the ${fmt(live.reserve_pct, 0)}% you keep = ${fmt(live.spare_kwh)} kWh
        → about <b>${fmt(live.to_devices_kwh)} kWh</b> for ${live.v2l ? "the house via V2L" : "phones and USB/12 V devices"}
        ${live.capacity_kwh ? nothing : html` · <span class="warn-text">set its usable battery size</span>`}</p>`;
    }
    return html`<div class="person">
      <div class="form-grid">
        <label>Name<input .value=${v.name || ""} @input=${set("name")} placeholder="e.g. Family car" /></label>
        <label>Battery sensor (%)<input list="rd-pct" .value=${v.battery_entity || ""} @input=${set("battery_entity")} placeholder="sensor.car_battery" /></label>
        <label>Range sensor (optional)<input list="rd-km" .value=${v.range_entity || ""} @input=${set("range_entity")} placeholder="sensor.car_range" /></label>
        <label>Usable battery (kWh)<input type="number" min="0" step="0.1" .value=${v.capacity_kwh ?? ""} @input=${set("capacity_kwh", true)} /></label>
        <label>Keep for driving (%)<input type="number" min="0" max="100" .value=${String(v.reserve_pct ?? 30)} @input=${set("reserve_pct", true)} /></label>
        <label>Reaches devices (%) <span class="muted">(default ${v.v2l ? 70 : 10})</span>
          <input type="number" min="1" max="100" .value=${v.efficiency_pct ?? ""} placeholder="auto" @input=${set("efficiency_pct", true)} /></label>
      </div>
      <div class="row wrap gap person-opts">
        <label class="check inline-check">
          <input type="checkbox" .checked=${!!v.v2l} @change=${(e) => { v.v2l = e.target.checked; dirty(); }} />
          <span>Can power the house (V2L / V2H) <span class="muted small">- runs mains appliances, not just USB/12 V</span></span>
        </label>
        <span class="grow"></span>
        <button class="danger-text" @click=${() => { h.vehicles.splice(i, 1); dirty(); }}>Remove ${v.name || "car"}</button>
      </div>
      ${summary}
    </div>`;
  }

  // Days this person/pet lasts on food and water they can actually use
  _coverageChips(owner, keys) {
    if (!owner.id) return nothing;
    return keys.map(([key, label, icon]) => {
      const r = this._r.requirements.find((q) => q.key === key);
      if (!r) return nothing;
      const c = r.per_consumer?.find((x) => x.id === owner.id);
      const days = c ? c.days : r.days;
      return html`<span class="chip ${c ? c.status : r.status}" title=${c?.items?.length ? `From: ${c.items.join(", ")}` : ""}>
        <ha-icon class="tiny" icon=${icon}></ha-icon> ${label} ${fmt(days)} d</span>`;
    });
  }

  _staplesEditor(owner, dirty) {
    owner.staples ??= [];
    return html`<div class="meds">
      ${owner.staples.map((st, i) => {
        const key = st.id ? `staple:${st.id}` : null;
        const res = key && this._r.requirements.find((q) => q.key === key);
        const linked = key ? this._s.items.filter((it) => it.provides?.[key]) : [];
        return html`<div class="med">
          <ha-icon icon="mdi:baby-bottle-outline"></ha-icon>
          <input class="grow" placeholder="Must-have (e.g. milk)" .value=${st.name || ""} @input=${(e) => { st.name = e.target.value; dirty(); }} />
          <label class="inline">Per day<input type="number" min="0" step="any" .value=${String(st.per_day ?? 2)} @input=${(e) => { st.per_day = Number(e.target.value); dirty(); }} /></label>
          <input class="unit-in" placeholder="bottles" .value=${st.unit || ""} @input=${(e) => { st.unit = e.target.value; dirty(); }} />
          <label class="inline" title="Water needed to make it up each day, e.g. formula milk">+ water L/day
            <input type="number" min="0" step="0.05" .value=${st.water_l_per_day ?? ""} placeholder="0" @input=${(e) => { st.water_l_per_day = e.target.value ? Number(e.target.value) : null; dirty(); }} /></label>
          ${res ? html`<span class="chip ${res.status}">${fmt(res.days)} d</span>` : nothing}
          ${key
            ? html`<button class="text" title="Which stock item this comes from" @click=${() => this._openLinkDialog(owner, st)}>
                <ha-icon icon="mdi:link-variant"></ha-icon>${linked.length ? linked.map((it) => it.name).join(", ") : "Link stock"}</button>`
            : html`<span class="muted small">Save, then link stock</span>`}
          <button class="icon" @click=${() => { owner.staples.splice(i, 1); dirty(); }}><ha-icon icon="mdi:delete"></ha-icon></button>
        </div>`;
      })}
      <button class="text" @click=${() => { owner.staples.push({ name: "", per_day: 2, unit: "serving" }); dirty(); }}>
        <ha-icon icon="mdi:plus"></ha-icon>Add daily must-have (milk, formula, nappies…)</button>
    </div>`;
  }

  _openLinkDialog(person, staple) {
    const key = `staple:${staple.id}`;
    const current = this._s.items.find((it) => it.provides?.[key]);
    this._dialog = {
      type: "link",
      person,
      staple,
      key,
      draft: {
        item_id: current?.id || "",
        per: current ? current.provides[key] : 1,
        only: current ? (current.only_for || []).includes(person.id) : true,
      },
    };
  }

  _linkDialog(d) {
    const { draft, staple, person } = d;
    const item = this._s.items.find((it) => it.id === draft.item_id);
    const what = staple.name || "must-have";
    return html`
      <h2>Link ${person.name}'s ${what}</h2>
      <p class="muted">Which stock item is it? Its days then come from how much of that item you have.</p>
      <div class="form-grid">
        <label class="span2">Stock item
          <select @change=${(e) => { draft.item_id = e.target.value; this.requestUpdate(); }}>
            <option value="">Choose…</option>
            ${Object.entries(this._meta.categories).map(([cat, meta]) => {
              const rows = this._s.items.filter((it) => it.category === cat);
              return rows.length
                ? html`<optgroup label=${meta.label}>${rows.map((it) => html`<option value=${it.id} ?selected=${it.id === draft.item_id}>${it.name}</option>`)}</optgroup>`
                : nothing;
            })}
          </select></label>
        <label>${staple.unit || "Servings"} in one ${item?.unit || "unit"}
          <input type="number" min="0" step="any" .value=${String(draft.per)} @input=${(e) => { draft.per = Number(e.target.value); this.requestUpdate(); }} /></label>
        <label class="check inline-check">
          <input type="checkbox" .checked=${draft.only} @change=${(e) => { draft.only = e.target.checked; this.requestUpdate(); }} />
          <span>Only for ${person.name}</span></label>
      </div>
      ${item && draft.per > 0
        ? html`<p class="muted small">${fmt(draft.per)} ${staple.unit || "servings"} per ${item.unit} at ${fmt(staple.per_day)} a day
            = ${fmt(draft.per / (staple.per_day || 1))} days per ${item.unit}.</p>`
        : nothing}
      <div class="dialog-actions">
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" ?disabled=${!draft.item_id || !(draft.per > 0)} @click=${() => this._saveLink(d)}>Link</button>
      </div>`;
  }

  async _saveLink(d) {
    const { draft, key, person, staple } = d;
    const it = clone(this._s.items.find((x) => x.id === draft.item_id));
    it.provides = { ...(it.provides || {}), [key]: draft.per };
    const only = (it.only_for || []).filter((id) => id !== person.id);
    it.only_for = draft.only ? [...only, person.id] : only;
    await this._apply("item.save", it, `${it.name} linked to ${person.name}'s ${staple.name || "must-have"}`);
    this._dialog = null;
  }

  _medsEditor(owner, dirty) {
    owner.meds ??= [];
    const meds = this._r.meds;
    return html`<div class="meds">
      ${owner.meds.map((md, i) => {
        const res = meds.find((x) => x.id === md.id);
        return html`<div class="med">
          <ha-icon icon="mdi:pill"></ha-icon>
          <input class="grow" placeholder="Medicine" .value=${md.name || ""} @input=${(e) => { md.name = e.target.value; dirty(); }} />
          <label class="inline">Per day<input type="number" min="0" step="any" .value=${String(md.per_day ?? 1)} @input=${(e) => { md.per_day = Number(e.target.value); dirty(); }} /></label>
          <label class="inline">In stock<input type="number" min="0" step="any" .value=${String(md.stock ?? 0)} @input=${(e) => { md.stock = Number(e.target.value); dirty(); }} /></label>
          <label class="inline">Reorder lead (d)<input type="number" min="0" .value=${String(md.reorder_lead_days ?? 7)} @input=${(e) => { md.reorder_lead_days = Number(e.target.value); dirty(); }} /></label>
          ${res ? html`<span class="chip ${res.reorder_due ? "bad" : res.days < this._r.target_days ? "warn" : "ok"}">${fmt(res.days)} d${res.reorder_due ? " · reorder" : ""}</span>` : nothing}
          <button class="icon" @click=${() => { owner.meds.splice(i, 1); dirty(); }}><ha-icon icon="mdi:delete"></ha-icon></button>
        </div>`;
      })}
      <button class="text" @click=${() => { owner.meds.push({ name: "", per_day: 1, stock: 0, reorder_lead_days: 7, unit: "dose" }); dirty(); }}>
        <ha-icon icon="mdi:plus"></ha-icon>Add regular medicine</button>
    </div>`;
  }

  async _saveHousehold() {
    const h = this._draft.household;
    await this._apply("household.update", {
      target_days: h.target_days,
      profile: h.profile,
      people: h.people.filter((p) => p.name?.trim()),
      pets: h.pets.filter((p) => p.name?.trim()),
      devices: h.devices.filter((d) => d.name?.trim()),
      vehicles: (h.vehicles || []).filter((v) => v.name?.trim()),
    }, "Household saved");
    this._resetDraft();
  }

  // ------------------------------------------------------------------ tasks

  _renderTasks() {
    const tasks = this._r.tasks;
    return html`
      <div class="row wrap gap">
        <p class="muted grow">Rotation and checks that keep your stock usable. They also show up in the Maintenance to-do list and the Readiness calendar.</p>
        <button class="primary" @click=${() => (this._dialog = { type: "task", isNew: true, draft: { name: "", interval_days: 90, next_due: today() } })}>
          <ha-icon icon="mdi:plus"></ha-icon>New task</button>
      </div>
      <div class="card flush">
        ${tasks.map((t) => html`<div class="item">
          <ha-icon icon=${t.icon || "mdi:checkbox-marked-circle-outline"} class=${t.due_in <= 0 ? "warn" : ""}></ha-icon>
          <div class="item-main" @click=${() => (this._dialog = { type: "task", isNew: false, draft: clone(this._s.tasks.find((x) => x.id === t.id)) })}>
            <div class="item-name">${t.name}</div>
            <div class="muted small">${t.once ? "One-off" : `Every ${t.interval_days} days`}${t.last_done ? ` · last done ${t.last_done}` : ""}</div>
          </div>
          <span class="chip ${t.due_in < 0 ? "bad" : t.due_in <= 0 ? "warn" : ""}">
            ${t.due_in < 0 ? `${-t.due_in} d overdue` : t.due_in === 0 ? "Today" : `in ${t.due_in} d`}</span>
          <button class="icon" title="Snooze 7 days" @click=${() => this._apply("task.snooze", { id: t.id, days: 7 }, "Snoozed 7 days")}><ha-icon icon="mdi:alarm-snooze"></ha-icon></button>
          <button title="Done" @click=${() => this._apply("task.complete", { id: t.id }, `Done - next ${t.name.toLowerCase()} scheduled`)}><ha-icon icon="mdi:check"></ha-icon>Done</button>
        </div>`)}
      </div>
    `;
  }

  _taskDialog(d) {
    const draft = d.draft;
    const set = (k, num) => (e) => { draft[k] = num ? Number(e.target.value) : e.target.value; this.requestUpdate(); };
    return html`
      <h2>${d.isNew ? "New task" : "Edit task"}</h2>
      <div class="form-grid">
        <label class="span2">Task<input .value=${draft.name} @input=${set("name")} placeholder="e.g. Rotate tinned food" /></label>
        <label class="check inline-check span2"><input type="checkbox" .checked=${!!draft.once} @change=${(e) => { draft.once = e.target.checked; this.requestUpdate(); }} />
          <span>One-off <span class="muted small">(disappears when done)</span></span></label>
        ${draft.once ? nothing : html`<label>Repeat every (days)<input type="number" min="1" .value=${String(draft.interval_days)} @input=${set("interval_days", true)} /></label>`}
        <label>Next due<input type="date" .value=${draft.next_due || ""} @input=${set("next_due")} /></label>
      </div>
      <div class="dialog-actions">
        ${!d.isNew ? html`<button class="danger-text" @click=${async () => { await this._apply("task.delete", { id: draft.id }, "Deleted"); this._dialog = null; }}>Delete</button>` : nothing}
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" ?disabled=${!draft.name} @click=${async () => { await this._apply("task.save", draft, "Saved"); this._dialog = null; }}>Save</button>
      </div>`;
  }

  // ------------------------------------------------------------------ plan

  _tmpl() {
    return this._meta.plan_templates || {};
  }

  _regionNote() {
    const region = this._meta.region;
    if (!region) return nothing;
    const rep = this._meta.region_report;
    const names = (xs) => (xs || []).filter(Boolean).join(", ");
    return html`<p class="muted small">
      Region: <b>${region.name}</b> (emergency ${region.emergency}, cash in ${region.currency_symbol}). Change it under
      Settings → Devices &amp; services → Readiness → Configure.
      ${rep
        ? html`<br />Switched from ${rep.from || "no region"} to ${rep.to}.
            ${rep.added?.length ? html`Added: ${names(rep.added)}.` : nothing}
            ${rep.removed?.length ? html`Removed: ${names(rep.removed)}.` : nothing}
            ${rep.kept?.length ? html`Kept as you had them: ${names(rep.kept)}.` : nothing}`
        : nothing}
    </p>`;
  }

  _hours(h) {
    return h >= 48 && h % 24 === 0 ? `${h / 24} days` : `${h} h`;
  }

  _emergency() {
    return this._meta.region?.emergency || "112";
  }

  _kids() {
    return this._s.household.people.filter((p) => this._needsCollecting(p));
  }

  // Someone who is collected rather than finding their own way: under-11s by default, a teen (or anyone) when ticked
  _needsCollecting(p) {
    return p.needs_collecting ?? ["child", "toddler", "infant"].includes(p.age_band);
  }

  // Every child by name: "Ana", "Ana and Rui", "Ana, Rui and Sofia"
  _child() {
    const names = this._kids().map((k) => k.name).filter(Boolean);
    if (!names.length) return "the children";
    return names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  }

  _subst(text) {
    return String(text ?? "").replaceAll("{child}", this._child());
  }

  // The plan being edited, with every part present (older saves may lack some)
  _planModel() {
    if (!this._draft) this._resetDraft();
    const plan = this._draft.plan;
    plan.home ??= { address: "", notes: "" };
    for (const key of ["numbers", "circle", "places", "plans", "locations"]) plan[key] ??= [];
    plan.muster ??= clone(this._tmpl().muster || {});
    plan.radio ??= this._tmpl().radio || "";
    const m = plan.muster;
    m.pickups ??= [];
    m.checkins ??= { start: "10:00", end: "18:00", every_hours: 4, window_min: 15 };
    if (m.reach_999 && !m.reach_emergency) m.reach_emergency = m.reach_999; // renamed in 1.4
    delete m.reach_999;
    for (const key of ["contact", "signal_rules", "do_not", "reach_emergency"]) m[key] ??= [];
    return plan;
  }

  _checkinTimes(c) {
    const mins = (t) => {
      const [h, m] = String(t || "").split(":").map(Number);
      return Number.isFinite(h) && Number.isFinite(m) ? h * 60 + m : null;
    };
    const start = mins(c?.start);
    const end = mins(c?.end);
    const step = Number(c?.every_hours) * 60;
    if (start === null || end === null || !(step > 0) || end < start) return [];
    const out = [];
    for (let t = start; t <= end; t += step) out.push(`${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`);
    return out;
  }

  // Mirrors ops.who_label: situations first, so a step works whoever is where on the day
  _whoOptions(plan) {
    const h = this._s.household;
    const opts = (this._tmpl().who || []).map((w) => [w.value, w.label]);
    for (const p of [...this._kids(), ...h.pets]) opts.push([`has:${p.id}`, `Whoever has ${p.name}`]);
    for (const p of h.people) opts.push([`person:${p.id}`, p.name]);
    for (const p of plan.circle || []) if (p.id && p.name) opts.push([`person:${p.id}`, p.name]);
    return opts;
  }

  _whoLabel(who, plan) {
    return this._whoOptions(plan).find(([v]) => v === (who || "everyone"))?.[1] || "Someone";
  }

  _rallyPlaces(plan) {
    return (plan.places || []).filter((p) => p.kind === "home" || p.kind === "rally");
  }

  _signalPlaces(plan) {
    return (plan.places || []).filter((p) => p.kind === "signal");
  }

  _placeAddress(plan, p) {
    if (p.address) return p.address;
    if (p.kind === "home") return plan.home?.address || "";
    return (plan.circle || []).find((c) => c.id === p.person_id)?.address || "";
  }

  _move(list, i, delta, dirty) {
    const j = i + delta;
    if (j < 0 || j >= list.length) return;
    [list[i], list[j]] = [list[j], list[i]];
    dirty();
  }

  _movePlace(plan, place, delta, dirty) {
    const rally = this._rallyPlaces(plan);
    const j = rally.indexOf(place) + delta;
    if (j < 0 || j >= rally.length) return;
    const a = plan.places.indexOf(place);
    const b = plan.places.indexOf(rally[j]);
    [plan.places[a], plan.places[b]] = [plan.places[b], plan.places[a]];
    dirty();
  }

  _textList(list, dirty, { placeholder = "", add = "Add", letters = false } = {}) {
    return html`<div class="textlist">
      ${list.map((text, i) => html`<div class="row gap">
        <span class="bullet">${letters ? `${String.fromCharCode(97 + i)})` : "•"}</span>
        <input class="grow" .value=${text} placeholder=${placeholder} @input=${(e) => { list[i] = e.target.value; dirty(); }} />
        <button class="icon subtle" title="Remove" @click=${() => { list.splice(i, 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>
      </div>`)}
      <button class="text" @click=${() => { list.push(""); dirty(); }}><ha-icon icon="mdi:plus"></ha-icon>${add}</button>
    </div>`;
  }

  _renderPlan() {
    const plan = this._planModel();
    const dirty = () => { this._draft.dirty = true; this.requestUpdate(); };
    const saved = !this._draft.dirty;
    const sources = this._tmpl().sources || [];
    return html`
      ${this._draft.dirty
        ? html`<div class="savebar"><span class="grow">Unsaved changes</span>
            <button @click=${() => this._resetDraft()}>Discard</button>
            <button class="primary" @click=${() => this._savePlan()}>Save</button></div>`
        : nothing}
      ${this._regionNote()}
      <div class="card callout">
        <ha-icon icon="mdi:printer"></ha-icon>
        <div class="grow">
          <b>Keep paper copies.</b> In a real emergency Home Assistant, phones and the internet may all be down.
          Print the household plan for home and the grab bags, contact sheets for family and friends, and wallet cards
          for everyone, and one for each child's bag.
          ${saved ? nothing : html`<br /><span class="warn-text">Save your changes before printing.</span>`}
        </div>
        <div class="col gap">
          <button class="primary" ?disabled=${!saved} @click=${() => this._print(this._planHtml())}><ha-icon icon="mdi:printer"></ha-icon>Household plan</button>
          <button ?disabled=${!saved} @click=${() => this._openSheets()}><ha-icon icon="mdi:card-account-phone"></ha-icon>Contact sheets…</button>
          <button ?disabled=${!saved} @click=${() => this._print(this._walletHtml())}><ha-icon icon="mdi:card-account-details"></ha-icon>Wallet cards</button>
          <button class="text" ?disabled=${!saved} @click=${() => this._download(this._planHtml(), "emergency-plan")}><ha-icon icon="mdi:download"></ha-icon>Save plan as a file</button>
        </div>
      </div>
      ${this._planHousehold(plan, dirty)}
      ${this._planCircle(plan, dirty)}
      ${this._planMuster(plan, dirty)}
      ${this._planActions(plan, dirty)}
      ${this._planNumbers(plan, dirty)}
      <div class="card">
        <h3>Where things are</h3>
        ${plan.locations.map((row, i) => html`<div class="row gap">
            <input class="half" placeholder="What (water valve, fuse box, grab bag…)" .value=${row.label || ""} @input=${(e) => { row.label = e.target.value; dirty(); }} />
            <input class="grow" placeholder="Where" .value=${row.value || ""} @input=${(e) => { row.value = e.target.value; dirty(); }} />
            <button class="icon subtle" @click=${() => { plan.locations.splice(i, 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>
          </div>`)}
        <button class="text" @click=${() => { plan.locations.push({ label: "", value: "" }); dirty(); }}><ha-icon icon="mdi:plus"></ha-icon>Add location</button>
      </div>
      <div class="card">
        <h3>Notes</h3>
        <textarea rows="4" .value=${plan.notes || ""} @input=${(e) => { plan.notes = e.target.value; dirty(); }}
          placeholder="Anything else: spare keys, who checks on the neighbours…"></textarea>
      </div>
      <p class="muted small">Based on: ${sources.map((s, i) => html`${i ? " · " : ""}<a href=${s.url} target="_blank" rel="noreferrer">${s.title}</a>`)}</p>
    `;
  }

  _planHousehold(plan, dirty) {
    return html`<div class="card">
      <h3>Our household</h3>
      <div class="form-grid">
        <label>Household name <span class="muted">(for the sheets and cards)</span>
          <input .value=${plan.household_name || ""} placeholder="e.g. The Baden-Powells" @input=${(e) => { plan.household_name = e.target.value; dirty(); }} /></label>
        <label>Home address
          <textarea rows="2" .value=${plan.home.address || ""} @input=${(e) => { plan.home.address = e.target.value; dirty(); }}></textarea></label>
        <label class="span2">Finding us <span class="muted">(directions, what3words, gate code)</span>
          <input .value=${plan.home.notes || ""} @input=${(e) => { plan.home.notes = e.target.value; dirty(); }} /></label>
      </div>
      <p class="muted small">Everyone's mobile numbers are on the Household tab.</p>
    </div>`;
  }

  _planCircle(plan, dirty) {
    const roles = this._tmpl().roles || {};
    const set = (c, key) => (e) => { c[key] = e.target.value; dirty(); };
    return html`<div class="card">
      <div class="row"><h3 class="grow">Family & friends <span class="muted small">(not living with us)</span></h3>
        <button @click=${() => { plan.circle.push({ name: "", relationship: "", phone: "", alt_phone: "", address: "", roles: [], sheet: true, notes: "" }); dirty(); }}>
          <ha-icon icon="mdi:account-plus"></ha-icon>Add person</button></div>
      <p class="muted small">People you'd contact, go to or check on. What you tick here builds the muster plan and what their contact sheet asks of them.</p>
      ${plan.circle.map((c, i) => html`<div class="person">
        <div class="form-grid three">
          <label>Name<input .value=${c.name || ""} placeholder="e.g. Grandma" @input=${set(c, "name")} /></label>
          <label>Relationship<input .value=${c.relationship || ""} placeholder="e.g. Mum's sister" @input=${set(c, "relationship")} /></label>
          <label>Mobile<input type="tel" .value=${c.phone || ""} @input=${set(c, "phone")} /></label>
          <label>Other phone<input type="tel" .value=${c.alt_phone || ""} @input=${set(c, "alt_phone")} /></label>
          <label class="span2">Address<input .value=${c.address || ""} @input=${set(c, "address")} /></label>
        </div>
        <div class="chips">
          ${Object.entries(roles).map(([key, r]) => {
            const on = (c.roles || []).includes(key);
            return html`<button class=${on ? "chip-btn active" : "chip-btn"}
              @click=${() => { c.roles = on ? c.roles.filter((x) => x !== key) : [...(c.roles || []), key]; dirty(); }}>
              ${on ? html`<ha-icon icon="mdi:check"></ha-icon>` : nothing}${this._subst(r.label)}</button>`;
          })}
        </div>
        <div class="row wrap gap person-opts">
          <label class="check inline-check"><input type="checkbox" .checked=${c.sheet !== false} @change=${(e) => { c.sheet = e.target.checked; dirty(); }} />
            <span>Gets a contact sheet</span></label>
          <input class="grow" placeholder="Notes (e.g. needs checking on, has a wood burner)" .value=${c.notes || ""} @input=${set(c, "notes")} />
          <button class="danger-text" @click=${() => { plan.circle.splice(i, 1); dirty(); }}>Remove</button>
        </div>
      </div>`)}
    </div>`;
  }

  _planNumbers(plan, dirty) {
    const have = (s) => plan.numbers.some((n) => (n.label || "").toLowerCase().startsWith(s.toLowerCase().split(" (")[0]));
    const missing = (this._tmpl().number_suggestions || []).filter((s) => !have(s));
    const set = (n, key) => (e) => { n[key] = e.target.value; dirty(); };
    return html`<div class="card">
      <h3>Important numbers & addresses</h3>
      <p class="muted small">Address or policy number only where it helps: a school, the health centre, the insurer.</p>
      ${plan.numbers.map((n, i) => html`<div class="num-row">
        <input class="nr-label" placeholder="Who or what" .value=${n.label || ""} @input=${set(n, "label")} />
        <input class="nr-phone" type="tel" placeholder="Phone" .value=${n.phone || ""} @input=${set(n, "phone")} />
        <input class="nr-addr" placeholder="Address or policy number (optional)" .value=${n.address || ""} @input=${set(n, "address")} />
        <button class="icon subtle" title="Remove" @click=${() => { plan.numbers.splice(i, 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>
      </div>`)}
      <div class="chips">
        ${missing.map((s) => html`<button class="chip-btn" @click=${() => { plan.numbers.push({ label: s, phone: "", address: "", notes: "" }); dirty(); }}><ha-icon icon="mdi:plus"></ha-icon>${s}</button>`)}
        <button class="chip-btn" @click=${() => { plan.numbers.push({ label: "", phone: "", address: "", notes: "" }); dirty(); }}><ha-icon icon="mdi:plus"></ha-icon>Other</button>
      </div>
    </div>`;
  }

  _planMuster(plan, dirty) {
    const m = plan.muster;
    const rally = this._rallyPlaces(plan);
    const signal = this._signalPlaces(plan);
    const refuges = plan.circle.filter((c) => c.name && (c.roles || []).includes("refuge") && !plan.places.some((p) => p.person_id === c.id));
    const times = this._checkinTimes(m.checkins);
    const dependants = [...this._kids(), ...this._s.household.pets];
    const unpicked = dependants.filter((k) => !m.pickups.some((p) => p.who_id === k.id));
    const circle = plan.circle.filter((c) => c.name);
    const setM = (key) => (e) => { m[key] = e.target.value; dirty(); };
    const setC = (key, num) => (e) => { m.checkins[key] = num ? Number(e.target.value) : e.target.value; dirty(); };
    return html`<div class="card muster">
      <h3><ha-icon icon="mdi:map-marker-multiple"></ha-icon> If we're separated: muster plan</h3>
      <p class="muted small">Agree this now so nobody goes looking for anyone. Everyone heads for these places in order,
        and whoever is at home stays put, so you can't keep missing each other.</p>

      <h4>The rule</h4>
      <textarea rows="2" .value=${m.stay_put || ""} @input=${setM("stay_put")}></textarea>

      <h4>Where to go, in order</h4>
      ${rally.map((p, i) => html`<div class="place-row">
        <span class="step-num">${i + 1}</span>
        <div class="grow">
          <div class="form-grid">
            <label>Place<input .value=${p.name || ""} @input=${(e) => { p.name = e.target.value; dirty(); }} /></label>
            <label>Address<input .value=${p.address || ""} placeholder=${this._placeAddress(plan, { ...p, address: "" }) || ""}
              @input=${(e) => { p.address = e.target.value; dirty(); }} /></label>
          </div>
          ${i < rally.length - 1
            ? html`<label class="inline-label">Go to the next place if
                <input class="grow" .value=${p.move_on || ""} placeholder="you can't get there safely" @input=${(e) => { p.move_on = e.target.value; dirty(); }} /></label>`
            : nothing}
        </div>
        <div class="col">
          <button class="icon subtle" title="Earlier" @click=${() => this._movePlace(plan, p, -1, dirty)}><ha-icon icon="mdi:arrow-up"></ha-icon></button>
          <button class="icon subtle" title="Later" @click=${() => this._movePlace(plan, p, 1, dirty)}><ha-icon icon="mdi:arrow-down"></ha-icon></button>
          ${p.kind !== "home"
            ? html`<button class="icon subtle" title="Remove" @click=${() => { plan.places.splice(plan.places.indexOf(p), 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>`
            : nothing}
        </div>
      </div>`)}
      <div class="chips">
        ${refuges.map((c) => html`<button class="chip-btn" @click=${() => {
          plan.places.push({ name: `${c.name}'s house`, kind: "rally", address: "", person_id: c.id, move_on: "", notes: "" });
          dirty();
        }}><ha-icon icon="mdi:plus"></ha-icon>${c.name}'s house</button>`)}
        <button class="chip-btn" @click=${() => { plan.places.push({ name: "", kind: "rally", address: "", move_on: "", notes: "" }); dirty(); }}>
          <ha-icon icon="mdi:plus"></ha-icon>Another place</button>
      </div>
      ${plan.circle.some((c) => (c.roles || []).includes("refuge"))
        ? nothing
        : html`<p class="muted small">Tick "We can go there" on family & friends to add their houses here.</p>`}

      <h4>Arriving somewhere and nobody's there</h4>
      <textarea rows="2" .value=${m.wait || ""} @input=${setM("wait")}></textarea>
      <label>Note spot <span class="muted">(where you leave a note at home)</span>
        <input .value=${m.note_spot || ""} placeholder="e.g. inside the porch, under the blue pot" @input=${setM("note_spot")} /></label>

      <h4>Who collects whom</h4>
      ${m.pickups.map((pk, i) => html`<div class="person">
        <div class="form-grid">
          <label>Who
            <select @change=${(e) => { pk.who_id = e.target.value; dirty(); }}>
              ${dependants.map((k) => html`<option value=${k.id} ?selected=${pk.who_id === k.id}>${k.name}</option>`)}
            </select></label>
          <label>Backup person
            <select @change=${(e) => { pk.backup_id = e.target.value; dirty(); }}>
              <option value="">None</option>
              ${circle.map((c) => html`<option value=${c.id} ?selected=${pk.backup_id === c.id}>${c.name}</option>`)}
            </select></label>
          <label class="span2">Plan<textarea rows="2" .value=${pk.rule || ""} @input=${(e) => { pk.rule = e.target.value; dirty(); }}></textarea></label>
        </div>
        <div class="row"><span class="grow"></span><button class="danger-text" @click=${() => { m.pickups.splice(i, 1); dirty(); }}>Remove</button></div>
      </div>`)}
      <div class="chips">${unpicked.map((k) => html`<button class="chip-btn" @click=${() => {
        m.pickups.push({ who_id: k.id, rule: this._pickupDefault(k), backup_id: "" });
        dirty();
      }}><ha-icon icon="mdi:plus"></ha-icon>${k.name}</button>`)}</div>
      ${this._kids().length
        ? html`<p class="muted small">UK guidance: if the school or local radio says "go in, stay in, tune in", don't collect
            ${this._child()}. The school looks after children until it's safe.</p>`
        : nothing}

      <h4>Staying in touch</h4>
      <label>Out-of-area contact (relay)
        <select @change=${(e) => { m.relay_id = e.target.value; dirty(); }}>
          <option value="">Choose someone…</option>
          ${circle.map((c) => html`<option value=${c.id} ?selected=${m.relay_id === c.id}>${c.name}</option>`)}
        </select></label>
      <p class="muted small">Someone outside the area that everyone texts. Local networks jam and they can pass messages on.</p>
      ${this._textList(m.contact, dirty, { add: "Add a step" })}
      <label>Every message says<input .value=${m.message_format || ""} @input=${setM("message_format")} /></label>

      <h4>Signal spot and check-ins</h4>
      ${signal.map((p) => html`<div class="row wrap gap number-row">
        <ha-icon icon="mdi:signal"></ha-icon>
        <input class="grow" placeholder="Where (e.g. lay-by at the top of the hill)" .value=${p.name || ""} @input=${(e) => { p.name = e.target.value; dirty(); }} />
        <input class="phone" placeholder="Which network works there" .value=${p.network || ""} @input=${(e) => { p.network = e.target.value; dirty(); }} />
        <input class="grow" placeholder="How to get there, how long" .value=${p.notes || ""} @input=${(e) => { p.notes = e.target.value; dirty(); }} />
        <button class="icon subtle" title="Remove" @click=${() => { plan.places.splice(plan.places.indexOf(p), 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>
      </div>`)}
      <button class="text" @click=${() => { plan.places.push({ name: "", kind: "signal", network: "", notes: "", address: "" }); dirty(); }}>
        <ha-icon icon="mdi:plus"></ha-icon>Add a signal spot</button>
      <div class="form-grid four">
        <label>From<input type="time" .value=${m.checkins.start || ""} @input=${setC("start")} /></label>
        <label>Until<input type="time" .value=${m.checkins.end || ""} @input=${setC("end")} /></label>
        <label>Every (hours)<input type="number" min="1" max="12" .value=${String(m.checkins.every_hours ?? 4)} @input=${setC("every_hours", true)} /></label>
        <label>For (minutes)<input type="number" min="5" max="60" .value=${String(m.checkins.window_min ?? 15)} @input=${setC("window_min", true)} /></label>
      </div>
      <p class="small"><b>Check-in times:</b> ${times.join(" · ") || "-"}</p>
      ${this._textList(m.signal_rules, dirty, { add: "Add a rule" })}

      <label>Radio for official news<input .value=${plan.radio || ""} placeholder="Station and FM frequency" @input=${(e) => { plan.radio = e.target.value; dirty(); }} /></label>

      <h4>How we reach ${this._emergency()} from home</h4>
      ${this._textList(m.reach_emergency, dirty, { add: "Add a way" })}

      <h4>Never</h4>
      ${this._textList(m.do_not, dirty, { add: "Add a rule" })}
    </div>`;
  }

  _pickupDefault(k) {
    return k.species
      ? `Whoever is at home takes ${k.name} in the carrier.`
      : `Whoever is at home collects ${k.name} from school. If ${k.name} is with a grandparent, collect them from there.`;
  }

  _planIcon(type) {
    return {
      power: "mdi:power-plug-off", flood: "mdi:home-flood", weather: "mdi:weather-snowy-heavy", evacuate: "mdi:exit-run",
      shelter: "mdi:home-lock", separated: "mdi:account-multiple-outline", medical: "mdi:hospital-box",
      earthquake: "mdi:home-alert", tsunami: "mdi:waves", wildfire: "mdi:fire",
    }[type] || "mdi:clipboard-list-outline";
  }

  _planActions(plan, dirty) {
    const templates = this._tmpl().plans || [];
    const types = {
      power: "Power cut", flood: "Flooding", weather: "Severe weather", evacuate: "Leave the house",
      shelter: "Go in, stay in", separated: "Separated", medical: "Medical",
      earthquake: "Earthquake", tsunami: "Tsunami", wildfire: "Wildfire", other: "Other",
    };
    const places = (plan.places || []).filter((p) => p.name).map((p) => p.name);
    return html`<div class="card">
      <div class="row wrap gap"><h3 class="grow">Action plans</h3>
        <select @change=${(e) => { if (e.target.value) { this._addPlan(plan, e.target.value, dirty); e.target.value = ""; } }}>
          <option value="">New plan from a template…</option>
          ${templates.map((t) => html`<option value=${t.key}>${this._subst(t.title)}</option>`)}
          <option value="blank">Blank plan</option>
        </select></div>
      <p class="muted small">What each of us does in a particular emergency. "Whoever is at home" works whoever that is on the day.</p>
      <datalist id="rd-places">${places.map((n) => html`<option value=${n}></option>`)}</datalist>
      ${plan.plans.map((pl, pi) => this._planEditor(plan, pl, pi, types, dirty))}
    </div>`;
  }

  _addPlan(plan, key, dirty) {
    const t = (this._tmpl().plans || []).find((x) => x.key === key);
    const row = t
      ? {
          title: this._subst(t.title), type: t.type, when: this._subst(t.when),
          steps: t.steps.map((s) => ({ ...s, do: this._subst(s.do), fallbacks: s.fallbacks.map((f) => this._subst(f)) })),
          do_not: t.do_not.map((d) => this._subst(d)),
        }
      : { title: "New plan", type: "other", when: "", steps: [], do_not: [] };
    // "Come home" falls back to the other places on the muster list, in order
    for (const step of row.steps.filter((s) => s.who === "away" && /come home/i.test(s.do) && !s.fallbacks.length)) {
      step.fallbacks = this._rallyPlaces(plan).filter((p) => p.kind !== "home" && p.name).map((p) => p.name);
    }
    row._key = `new-${Date.now()}`;
    plan.plans.push(row);
    this._openPlanId = row._key;
    dirty();
  }

  _planEditor(plan, pl, pi, types, dirty) {
    const key = pl.id || pl._key;
    const open = this._openPlanId === key;
    const who = this._whoOptions(plan);
    const set = (obj, k) => (e) => { obj[k] = e.target.value; dirty(); };
    return html`<div class="plan-card ${open ? "open" : ""}">
      <div class="kit-head" @click=${() => { this._openPlanId = open ? null : key; this.requestUpdate(); }}>
        <ha-icon icon=${this._planIcon(pl.type)}></ha-icon>
        <div class="grow">
          <div class="item-name">${pl.title || "Untitled plan"}</div>
          <div class="muted small">${pl.when || types[pl.type] || ""} · ${pl.steps.length} step${pl.steps.length === 1 ? "" : "s"}</div>
        </div>
        <ha-icon icon=${open ? "mdi:chevron-up" : "mdi:chevron-down"}></ha-icon>
      </div>
      ${open
        ? html`<div class="kit-body">
            <div class="form-grid">
              <label>Title<input .value=${pl.title || ""} @input=${set(pl, "title")} /></label>
              <label>Type
                <select @change=${set(pl, "type")}>${Object.entries(types).map(([v, l]) => html`<option value=${v} ?selected=${pl.type === v}>${l}</option>`)}</select></label>
              <label class="span2">When this applies<input .value=${pl.when || ""} @input=${set(pl, "when")} /></label>
            </div>
            <h4>Steps</h4>
            ${pl.steps.map((st, si) => html`<div class="step">
              <span class="step-num">${si + 1}</span>
              <div class="grow">
                <div class="form-grid">
                  <label>Who
                    <select @change=${set(st, "who")}>${who.map(([v, l]) => html`<option value=${v} ?selected=${(st.who || "everyone") === v}>${l}</option>`)}</select></label>
                  <label>When<input .value=${st.when || ""} placeholder="e.g. straight away, by dark" @input=${set(st, "when")} /></label>
                  <label>Remind me after (hours)<input type="number" min="0" step="1" placeholder="Straight away"
                    .value=${st.after_hours ?? ""} @input=${(e) => { st.after_hours = e.target.value === "" ? null : Number(e.target.value); dirty(); }} /></label>
                  <label class="span2">Does what<textarea rows="2" .value=${st.do || ""} @input=${set(st, "do")}></textarea></label>
                  <label class="span2">Where<input list="rd-places" .value=${st.where || ""} @input=${set(st, "where")} /></label>
                </div>
                <div class="muted small">If that's not possible:</div>
                ${this._textList((st.fallbacks ??= []), dirty, { letters: true, add: "Add a fallback", placeholder: "e.g. Grandma's house" })}
              </div>
              <div class="col">
                <button class="icon subtle" title="Earlier" @click=${() => this._move(pl.steps, si, -1, dirty)}><ha-icon icon="mdi:arrow-up"></ha-icon></button>
                <button class="icon subtle" title="Later" @click=${() => this._move(pl.steps, si, 1, dirty)}><ha-icon icon="mdi:arrow-down"></ha-icon></button>
                <button class="icon subtle" title="Remove" @click=${() => { pl.steps.splice(si, 1); dirty(); }}><ha-icon icon="mdi:close"></ha-icon></button>
              </div>
            </div>`)}
            <button class="text" @click=${() => { pl.steps.push({ who: "everyone", do: "", where: "", when: "", fallbacks: [] }); dirty(); }}>
              <ha-icon icon="mdi:plus"></ha-icon>Add a step</button>
            <h4>Never</h4>
            ${this._textList((pl.do_not ??= []), dirty, { add: "Add a rule" })}
            <div class="dialog-actions">
              <button class="danger-text" @click=${() => { plan.plans.splice(pi, 1); dirty(); }}>Delete plan</button>
            </div>
          </div>`
        : nothing}
    </div>`;
  }

  async _savePlan() {
    const plan = clone(this._draft.plan);
    for (const pl of plan.plans || []) delete pl._key;
    await this._apply("plan.save", plan, "Plan saved");
    this._openPlanId = null;
    this._resetDraft();
  }

  // ------------------------------------------------------------------ print-outs

  // Every printout is a light paper page, whatever the theme or the phone's dark mode
  _doc(title, css, body) {
    return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light only">
<title>${esc(title)}</title><style>:root{color-scheme:light only}html,body{background:#fff;color:#111}
${css}
@media screen and (max-width:600px){body{margin:14px}.cols{columns:1}table{font-size:12px}}</style></head><body>${body}</body></html>`;
  }

  // Household plan and contact sheets: same look as the wallet cards and the printed kids' cards
  _printCss() {
    const ink = "#1F2C66";
    const head = `"Jost","Futura","Avenir Next","Century Gothic","Segoe UI",sans-serif`;
    return `body{font:12.5px/1.5 "Libre Caslon Text",Georgia,"Times New Roman",serif;margin:24px;color:${ink};
-webkit-print-color-adjust:exact;print-color-adjust:exact}
h1{margin:0 0 6px;background:${ink};color:#fff;padding:8px 12px;font:800 20px/1.15 ${head};text-transform:uppercase;letter-spacing:.03em}
h2{margin:20px 0 8px;padding-bottom:3px;border-bottom:2px solid ${ink};font:800 14px/1.2 ${head};text-transform:uppercase;letter-spacing:.04em}
h3{margin:12px 0 4px;font:700 12px/1.2 ${head};text-transform:uppercase;letter-spacing:.04em}
table{border-collapse:collapse;width:100%}td,th{border:1px solid ${ink};padding:4px 6px;text-align:left;vertical-align:top}
th{background:${ink};color:#fff;font:700 10.5px/1.2 ${head};text-transform:uppercase;letter-spacing:.04em}
ul,ol{margin:4px 0;padding-left:20px}li{margin:2px 0}.muted{color:#55607f;font-style:italic}
.rule{border:2.5px solid ${ink};padding:8px 10px;margin:6px 0;font:700 13px/1.35 ${head}}
.cols{columns:2;column-gap:24px}.kit{break-inside:avoid;margin-bottom:8px}.kit ul{list-style:none;padding-left:4px}.page{break-after:page}.page:last-child{break-after:auto}
.box{border:1.5px solid ${ink};padding:8px 10px;margin-top:8px;line-height:2.4}
@media print{body{margin:10mm}h2,h3{break-after:avoid}tr{break-inside:avoid}}`;
  }

  _musterHtml(plan) {
    const m = plan.muster || {};
    const rally = this._rallyPlaces(plan);
    const signal = this._signalPlaces(plan);
    const relay = (plan.circle || []).find((c) => c.id === m.relay_id);
    const times = this._checkinTimes(m.checkins);
    const everyone = [...this._s.household.people, ...this._s.household.pets];
    const nameOf = (id) => everyone.find((k) => k.id === id)?.name || "";
    const circleName = (id) => (plan.circle || []).find((c) => c.id === id)?.name || "";
    const li = (rows) => (rows.length ? `<ul>${rows.map((r) => `<li>${r}</li>`).join("")}</ul>` : "");
    return `${m.stay_put ? `<div class="rule">${esc(m.stay_put)}</div>` : ""}
<h3>Where to go, in order</h3>
<ol>${rally.map((p, i) => `<li><b>${esc(p.name)}</b>${this._placeAddress(plan, p) ? ` - ${esc(this._placeAddress(plan, p))}` : ""}${
      i < rally.length - 1 ? `<br><span class="muted">Go to the next place if ${esc(p.move_on || "you can't get there safely")}.</span>` : ""}</li>`).join("")}</ol>
${m.wait ? `<p>${esc(m.wait)}</p>` : ""}${m.note_spot ? `<p><b>Note spot:</b> ${esc(m.note_spot)}</p>` : ""}
${(m.pickups || []).length ? `<h3>Who collects whom</h3>${li(m.pickups.map((pk) =>
      `<b>${esc(nameOf(pk.who_id))}:</b> ${esc(pk.rule)}${pk.backup_id ? ` Backup: ${esc(circleName(pk.backup_id))}.` : ""}`))}` : ""}
<h3>Staying in touch</h3>
${li([
      ...(m.contact || []).map(esc),
      ...(relay ? [`<b>Relay contact:</b> ${esc(relay.name)} ${esc(relay.phone || "")}${relay.alt_phone ? ` / ${esc(relay.alt_phone)}` : ""}`] : []),
      ...(m.message_format ? [`<b>Every message says:</b> ${esc(m.message_format)}`] : []),
      ...(plan.radio ? [`<b>Radio:</b> ${esc(plan.radio)}`] : []),
    ])}
${times.length || signal.length ? `<h3>Signal spot and check-ins</h3>
${times.length ? `<p><b>Check-in times:</b> ${times.join(" · ")} (${esc(m.checkins?.window_min || 15)} minutes each)</p>` : ""}
${li(signal.map((p) => `<b>${esc(p.name)}</b>${p.network ? ` (${esc(p.network)})` : ""}${p.notes ? ` - ${esc(p.notes)}` : ""}`))}
${li((m.signal_rules || []).map(esc))}` : ""}
${(m.reach_emergency || []).length ? `<h3>How we reach ${esc(this._emergency())} from home</h3>${li(m.reach_emergency.map(esc))}` : ""}
${(m.do_not || []).length ? `<h3>Never</h3>${li(m.do_not.map(esc))}` : ""}`;
  }

  // A printed table without columns that are empty on every row
  _table(rows, headers = null) {
    const blank = (c) => !String(c ?? "").replace(/<br>|&nbsp;|-/g, "").trim();
    const width = Math.max(headers?.length || 0, ...rows.map((r) => r.length));
    const keep = [...Array(width).keys()].filter((i) => rows.some((r) => !blank(r[i])));
    if (!rows.length || !keep.length) return "";
    const head = headers ? `<tr>${keep.map((i) => `<th>${headers[i]}</th>`).join("")}</tr>` : "";
    return `<table>${head}${rows.map((r) => `<tr>${keep.map((i) => `<td>${r[i] ?? ""}</td>`).join("")}</tr>`).join("")}</table>`;
  }

  _plansHtml(plan) {
    return (plan.plans || []).map((pl) => `<h3>${esc(pl.title)}</h3>${pl.when ? `<p class="muted">When: ${esc(pl.when)}</p>` : ""}
${this._table(pl.steps.map((st) => [esc(this._whoLabel(st.who, plan)), esc(st.do), esc(st.where || ""),
  [st.after_hours ? `<b>After ${esc(this._hours(st.after_hours))}</b>` : "", esc(st.when || "")].filter(Boolean).join("<br>"),
  (st.fallbacks || []).map((f, i) => `${String.fromCharCode(97 + i)}) ${esc(f)}`).join("<br>")]),
  ["Who", "Does", "Where", "When", "If not possible"])}
${(pl.do_not || []).length ? `<ul>${pl.do_not.map((d) => `<li><b>Never:</b> ${esc(d)}</li>`).join("")}</ul>` : ""}`).join("");
  }

  _numbersHtml(plan) {
    const home = plan.home?.address
      ? `<p><b>Home:</b> ${esc(plan.home.address)}${plan.home.notes ? ` <span class="muted">· ${esc(plan.home.notes)}</span>` : ""}</p>`
      : "";
    const rows = (plan.numbers || []).filter((n) => n.label || n.phone || n.address).map((n) => [
      `${esc(n.label)}${n.address ? `<br><span class="muted">${esc(n.address)}</span>` : ""}`,
      n.phone ? `<b style="white-space:nowrap">${esc(n.phone)}</b>` : "",
    ]);
    return home + this._table(rows);
  }

  _circleHtml(plan) {
    const roles = this._tmpl().roles || {};
    const rows = plan.circle || [];
    return rows.length
      ? this._table(rows.map((p) => [
          `<b>${esc(p.name)}</b>${p.relationship ? `<br><span class="muted">${esc(p.relationship)}</span>` : ""}`,
          [p.phone, p.alt_phone].filter(Boolean).map((x) => `<span style="white-space:nowrap">${esc(x)}</span>`).join("<br>"),
          esc(p.address || ""),
          `${(p.roles || []).map((r) => esc(this._subst(roles[r]?.label || r))).join(", ")}${p.notes ? `<br><span class="muted">${esc(p.notes)}</span>` : ""}`,
        ]))
      : "";
  }

  _personLines(p) {
    return [
      ...(p.staples || []).map((st) => `${esc(st.name)} - ${fmt(st.per_day)} ${esc(st.unit || "")} a day${st.water_l_per_day ? ` (+${fmt(st.water_l_per_day)} L water to make up)` : ""}`),
      ...(p.meds || []).map((m) => `${esc(m.name)} - ${fmt(m.per_day)}/day`),
      ...(p.selective ? [`Eats: ${esc(this._eatsList(p).join(", ") || "nothing marked yet")}`] : []),
    ];
  }

  _planHtml() {
    const s = this._s;
    const r = this._r;
    const plan = s.plan;
    const byLoc = {};
    for (const i of s.items) {
      const qty = i.batches.reduce((a, b) => a + Number(b.qty), 0);
      if (qty > 0) (byLoc[i.location || "Unsorted"] ??= []).push(`${esc(i.name)} ×${fmt(qty)}`);
    }
    const people = [...s.household.people, ...s.household.pets];
    const section = (title, body) => (body && body.trim() ? `<h2>${title}</h2>${body}` : "");
    const list = (rows) => (rows.length ? `<ul>${rows.map((x) => `<li>${x}</li>`).join("")}</ul>` : "");
    const phones = (p) => [p.phone, p.alt_phone].filter(Boolean).map(esc).join("<br>");
    return this._doc("Household emergency plan", this._printCss(), `
<h1>${esc(plan.household_name || "Household")} emergency plan</h1>
<div class="rule">Emergency: ${esc(this._emergency())}${plan.radio ? ` · Radio: ${esc(plan.radio)}` : ""}</div>
<div class="muted">Printed ${today()} · target ${r.target_days} days · ${fmt(r.days_covered)} days covered</div>
${section("Important numbers &amp; addresses", this._numbersHtml(plan))}
${section("If we're separated", this._musterHtml(plan))}
${section("Action plans", this._plansHtml(plan))}
${section("Us", this._table(people.map((p) => [`<b>${esc(p.name)}</b>`, phones(p), this._personLines(p).join("<br>")])))}
${section("Family &amp; friends", this._circleHtml(plan))}
${section("Where things are", list((plan.locations || []).map((l) => `<b>${esc(l.label)}:</b> ${esc(l.value)}`)))}
${section("Stock by location", !Object.keys(byLoc).length ? "" : `<div class="cols">${Object.entries(byLoc).map(([loc, rows]) => `<b>${esc(loc)}</b>${list(rows)}`).join("")}</div>`)}
${section("Daily needs", this._table(r.requirements.filter((q) => q.daily && q.active).map((q) => [esc(q.name), `${fmt(q.daily, 2)} ${esc(q.unit)} per day`, q.have > 0 ? `${fmt(q.days)} days in stock` : ""]), ["Need", "Per day", "In stock"]))}
${section("Cars", (r.vehicles || []).length ? list([
  ...r.vehicles.map((v) => `<b>${esc(v.name)}</b>: ${fmt(v.level, 0)}% when printed${v.range_km !== null && v.range_km !== undefined ? ` (${fmt(v.range_km, 0)} km)` : ""}. ${v.v2l ? `Can run appliances via V2L - set the discharge limit to ${fmt(v.reserve_pct, 0)}%.` : "USB/12 V sockets for phones and power banks (car must be on)."} Keep ${fmt(v.reserve_pct, 0)}% for driving.`),
  "When severe weather is forecast, charge the cars fully.",
  "V2L: plug appliances into the adapter with an outdoor-rated lead. Never feed the house wiring through a socket - only through a changeover switch fitted by an electrician.",
]) : "")}
${section("Kits", s.kits.length ? `<p class="muted">☑ packed when printed · ☐ still missing</p><div class="cols">${s.kits.map((k) => `<div class="kit"><b>${esc(k.name)}</b>${list(k.items.map((i) => `${i.packed ? "☑" : "☐"} ${esc(i.name)}`))}</div>`).join("")}</div>` : "")}
${section("Notes", plan.notes ? `<p>${esc(plan.notes).replace(/\n/g, "<br>")}</p>` : "")}
${section("During an outage", list([
  "Keep fridge and freezer shut: fridge ~4 h, full freezer ~48 h.",
  "Eat fridge food first, then freezer, then long-life stock.",
  `Water ration: ${fmt(r.requirements.find((q) => q.key === "water_l")?.daily, 1)} L per day for the household.`,
  `${plan.radio ? `Radio for official news: ${esc(plan.radio)}.` : "Listen to local radio for instructions."} Save phone battery: low-power mode, check in at set times.`,
  "Never use barbecues, camping stoves or generators indoors (carbon monoxide).",
  "Check on neighbours, especially older people.",
]))}`);
  }

  _openSheets() {
    const circle = this._s.plan.circle || [];
    this._dialog = { type: "sheets", picked: circle.filter((c) => c.sheet !== false).map((c) => c.id), medical: false, blank: false };
  }

  _sheetsDialog(d) {
    const circle = this._s.plan.circle || [];
    const toggle = (key) => (e) => { d[key] = e.target.checked; this.requestUpdate(); };
    return html`
      <h2>Contact sheets</h2>
      <p class="muted">One page per person: how to reach you, where you'll go and what you'd ask of them.</p>
      ${circle.length
        ? circle.map((c) => html`<label class="check inline-check">
            <input type="checkbox" .checked=${d.picked.includes(c.id)}
              @change=${(e) => { d.picked = e.target.checked ? [...d.picked, c.id] : d.picked.filter((x) => x !== c.id); this.requestUpdate(); }} />
            <span>${c.name}${c.relationship ? html` <span class="muted">(${c.relationship})</span>` : nothing}</span></label>`)
        : html`<p class="warn-text small">Add family & friends to the plan first.</p>`}
      <h4>Also include</h4>
      <label class="check inline-check"><input type="checkbox" .checked=${d.medical} @change=${toggle("medical")} />
        <span>Must-haves and medicines <span class="muted small">(useful if ${this._child()} might be with them)</span></span></label>
      <label class="check inline-check"><input type="checkbox" .checked=${d.blank} @change=${toggle("blank")} />
        <span>A blank sheet to fill in by hand</span></label>
      <div class="dialog-actions">
        <span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button ?disabled=${!d.picked.length && !d.blank} @click=${() => this._download(this._sheetsHtml(d), "contact-sheets")}>Save as file</button>
        <button class="primary" ?disabled=${!d.picked.length && !d.blank} @click=${() => this._print(this._sheetsHtml(d))}>
          <ha-icon icon="mdi:printer"></ha-icon>Print</button>
      </div>`;
  }

  _sheetsHtml(d) {
    const s = this._s;
    const plan = s.plan;
    const m = plan.muster || {};
    const roles = this._tmpl().roles || {};
    const relay = (plan.circle || []).find((c) => c.id === m.relay_id);
    const times = this._checkinTimes(m.checkins);
    const rally = this._rallyPlaces(plan);
    const name = plan.household_name || "Our household";
    const phones = (p) => [p.phone, p.alt_phone].filter(Boolean).map(esc).join(" / ");
    const page = (who) => {
      const asks = who ? (who.roles || []).map((r) => roles[r]?.ask).filter(Boolean).map((a) => esc(this._subst(a))) : [];
      const medical = d.medical
        ? `<h2>Must-haves and medicines</h2><table>${[...s.household.people, ...s.household.pets]
            .map((p) => [p, this._personLines(p)]).filter(([, lines]) => lines.length)
            .map(([p, lines]) => `<tr><td><b>${esc(p.name)}</b></td><td>${lines.join("<br>")}</td></tr>`).join("")}</table>`
        : "";
      return `<div class="page">
<h1>${esc(name)}: emergency contact sheet</h1>
<div class="muted">${who ? `For ${esc(who.name)} · ` : ""}Printed ${today()} · please keep it somewhere you'll find it</div>
<h2>How to reach us</h2>
<table>${s.household.people.filter((p) => phones(p)).map((p) => `<tr><td><b>${esc(p.name)}</b></td><td>${phones(p)}</td></tr>`).join("")}
${plan.home?.address ? `<tr><td><b>Home</b></td><td>${esc(plan.home.address)}${plan.home.notes ? `<br><span class="muted">${esc(plan.home.notes)}</span>` : ""}</td></tr>` : ""}</table>
<p><b>Text rather than call</b>: texts get through when calls don't.${times.length ? ` We check messages at <b>${times.join(" · ")}</b>, so send before then.` : ""}</p>
${relay && relay.id !== who?.id ? `<p>If you can't reach us, text <b>${esc(relay.name)}</b> ${esc(relay.phone || "")}. They pass messages on for us.</p>` : ""}
<h2>If we can't get home</h2>
<p>We don't go looking for each other. We go to these places, in this order:</p>
<ol>${rally.map((p) => `<li><b>${esc(p.name)}${p.person_id && p.person_id === who?.id ? " (you)" : ""}</b>${this._placeAddress(plan, p) ? ` - ${esc(this._placeAddress(plan, p))}` : ""}</li>`).join("")}</ol>
${asks.length ? `<h2>What we'd ask of you</h2><ul>${asks.map((a) => `<li>${a}</li>`).join("")}</ul>` : ""}
${medical}
<h2>Your details</h2>
<p class="muted">Please fill this in and give us a copy.</p>
<div class="box">Name:<br>Phone:<br>Address:<br>Who lives with you:<br>Anything you'd need help with in an emergency:</div>
</div>`;
    };
    const pages = [...(plan.circle || []).filter((c) => d.picked.includes(c.id)).map(page), ...(d.blank ? [page(null)] : [])];
    return this._doc("Contact sheets", this._printCss(), pages.join(""));
  }

  _walletHtml() {
    const s = this._s;
    const plan = s.plan;
    const m = plan.muster || {};
    const relay = (plan.circle || []).find((c) => c.id === m.relay_id);
    const times = this._checkinTimes(m.checkins);
    const signal = this._signalPlaces(plan)[0];
    const rally = this._rallyPlaces(plan);
    const short = (a) => String(a || "").split(/\n|,/)[0].trim().slice(0, 42);
    const cards = [
      ...s.household.people.map((p) => ({ title: p.name })),
      ...this._kids().map((p) => ({ title: `${p.name}: school bag`, child: true, kid: p })),
    ];
    const card = (c) => `<div class="wcard">
<div class="ch"><span>${esc(c.title)}</span><i>${esc(plan.household_name || "Emergency card")}</i></div>
<div class="mid"><div class="wr">${c.child ? "Stay with your teacher. Only go with:" : "Don't look for anyone. Go to the next place:"}</div>
${c.child
  ? this._collectors(plan, c.kid).map((x) => `<div class="ln"><b>${esc(x.name)}</b>${x.phone ? ` ${esc(x.phone)}` : ""}</div>`).join("")
  : `<ol>${rally.map((p) => `<li><b>${esc(p.name)}</b> ${esc(short(this._placeAddress(plan, p)))}</li>`).join("")}</ol>`}
${c.child ? "" : `<div class="ln">${s.household.people.filter((p) => p.phone && !this._kids().includes(p)).map((p) => `${esc(p.name)} <b>${esc(p.phone)}</b>`).join(" · ")}</div>`}
${relay ? `<div class="ln">Relay: ${esc(relay.name)} <b>${esc(relay.phone || "")}</b></div>` : ""}
${!c.child && plan.radio ? `<div class="ln one">Radio: ${esc(plan.radio)}</div>` : ""}
${!c.child && times.length ? `<div class="ln">Check-ins ${times.join(" · ")}${signal ? ` at ${esc(signal.name)}` : ""}</div>` : ""}
</div><div class="ft"><i>${plan.home?.address ? `Home: ${esc(short(plan.home.address))}` : "Emergency"}</i><b>${esc(this._emergency())}</b></div>
</div>`;
    // Same look as the household's printed kids' cards: navy ink, a solid header band, a big emergency number
    const ink = "#1F2C66";
    const head = `"Jost","Futura","Avenir Next","Century Gothic","Segoe UI",sans-serif`;
    return this._doc("Wallet cards", `body{font:7.5pt/1.3 "Libre Caslon Text",Georgia,"Times New Roman",serif;margin:10mm;color:${ink};
-webkit-print-color-adjust:exact;print-color-adjust:exact}
.cards{display:flex;flex-wrap:wrap;gap:4mm}
.wcard{width:85.6mm;height:54mm;box-sizing:border-box;border:1px dashed #999;padding:2.4mm 3.2mm;overflow:hidden;break-inside:avoid;
display:flex;flex-direction:column;gap:1mm;background:#fff}
.ch{background:${ink};color:#fff;padding:.8mm 2mm;display:flex;justify-content:space-between;align-items:baseline;gap:2mm}
.ch span{font:800 9.5pt/1.1 ${head};text-transform:uppercase;letter-spacing:.03em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ch i{font-size:7pt;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wr{font:700 7pt/1.2 ${head};text-transform:uppercase;letter-spacing:.04em;border-bottom:1px solid ${ink};padding-bottom:.6mm}
.wcard ol{margin:0;padding-left:4mm}.who{font-weight:700}
.ln{border-bottom:.5px solid ${ink};padding-bottom:.4mm}.one{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.ft{flex-shrink:0}
.mid{flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column;gap:1mm}
.ft{display:flex;justify-content:space-between;align-items:center;border-top:1.5px solid ${ink};padding-top:.6mm}
.ft i{font-size:7pt}.ft b{font:800 13pt/1 ${head}}
p{margin:0 0 4mm}
@media screen and (max-width:600px){body{font-size:9pt}.wcard{width:100%;height:auto;min-height:54mm}}`,
      `<p>Cut out along the dashed lines. One for each wallet or phone case, and one for each child's bag.</p>
<div class="cards">${cards.map(card).join("")}</div>`);
  }

  // Pop-up windows are blocked or open in dark mode in the Home Assistant app, so the
  // printout is shown in a light preview inside the panel and printed from there.
  // Everyone a child may go with: the household's adults, anyone marked "can collect", and the child's backup collector
  _collectors(plan, kid) {
    const out = [];
    const add = (p) => { if (p?.name && !out.some((x) => x.name === p.name)) out.push({ name: p.name, phone: p.phone || p.alt_phone || "" }); };
    this._s.household.people.filter((p) => !this._needsCollecting(p)).forEach(add);
    (plan.circle || []).filter((x) => (x.roles || []).includes("collect")).forEach(add);
    (plan.muster?.pickups || []).filter((pk) => pk.who_id === kid?.id).forEach((pk) => add((plan.circle || []).find((x) => x.id === pk.backup_id)));
    return out;
  }

  _print(content) {
    const title = /<title>(.*?)<\/title>/.exec(content)?.[1] || "Printout";
    const d = { type: "preview", content, title, url: null };
    this._dialog = d;
    // A private link Home Assistant serves for 10 minutes: the phone's own browser can print, save as PDF and share
    this.hass.callWS({ type: "readiness/printout", html: content })
      .then((res) => {
        const u = new URL(res.url, location.origin);
        // In the Android app a plain link opens inside the app; an intent link hands it to the phone's browser
        d.url = this._inApp() && /Android/i.test(navigator.userAgent)
          ? `intent://${u.host}${u.pathname}${u.search}#Intent;scheme=${u.protocol.replace(":", "")};action=android.intent.action.VIEW;end`
          : u.href;
        this.requestUpdate();
      })
      .catch(() => { d.url = ""; this.requestUpdate(); });
  }

  _inApp() {
    // The panel can sit in a frame, so also ask the parent window; hass.auth.external is set by the companion apps
    const wins = [window, window.parent, window.top].filter(Boolean);
    const bridge = wins.some((w) => { try { return w.externalApp || w.webkit?.messageHandlers?.getExternalAuth; } catch (e) { return false; } });
    return Boolean(this.hass?.auth?.external || bridge || /Home ?Assistant\//i.test(navigator.userAgent));
  }

  _printFrame() {
    const frame = this.renderRoot.querySelector("iframe.preview-frame");
    try {
      frame.contentWindow.focus();
      frame.contentWindow.print();
    } catch (err) {
      this._notify("This browser can't print from here. Save the file and print that.");
    }
  }

  _previewDialog(d) {
    const name = d.title.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    return html`
      <div class="row gap preview-bar">
        <h2 class="grow">${d.title}</h2>
        <button @click=${() => (this._dialog = null)}>Close</button>
        ${this._inApp()
          ? nothing
          : html`<button @click=${() => this._download(d.content, name)}><ha-icon icon="mdi:download"></ha-icon>Save file</button>
              <button @click=${() => this._printFrame()}><ha-icon icon="mdi:printer"></ha-icon>Print</button>`}
        ${d.url
          ? html`<a class="button primary" href=${d.url} target="_blank" rel="noopener"><ha-icon icon="mdi:open-in-new"></ha-icon>Open in browser</a>`
          : html`<button class="primary" disabled>${d.url === "" ? "Couldn't prepare the link" : "Preparing link…"}</button>`}
      </div>
      ${this._inApp()
        ? html`<p class="muted small">Opens in your phone's browser. Print from there, or share or save it as a PDF. The link works for 10 minutes.</p>`
        : html`<p class="muted small">If Print or Save file does nothing here, use Open in browser: it opens the printout on its own page for 10 minutes.</p>`}
      <iframe class="preview-frame" title=${d.title} .srcdoc=${d.content}></iframe>`;
  }

  _download(content, name) {
    if (this._inApp()) return this._print(content); // the app can't download: open it in the phone's browser instead
    const blob = new Blob([content], { type: "text/html" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${name}-${today()}.html`;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  _printPlan() {
    this._print(this._planHtml());
  }

  _downloadPlan() {
    this._download(this._planHtml(), "emergency-plan");
  }

  // ------------------------------------------------------------------ outage

  _renderOutage() {
    const o = this._r.outage;
    const outage = this._s.outage;
    const water = this._r.requirements.find((q) => q.key === "water_l");
    const people = this._s.household.people.length || 1;
    if (!o.active) {
      return html`
        <div class="card hero empty">
          <ha-icon class="big" icon="mdi:power-plug-off"></ha-icon>
          <h2>Outage mode</h2>
          <p>Start this when the power, water or roads go. It counts the days, gives a daily routine and lets you
            log what you use so the numbers stay honest. Automations can start it with <code>readiness.start_outage</code>,
            e.g. when a UPS goes on battery.</p>
          ${this._s.plan.plans?.length
            ? html`<label class="plan-pick">Follow a plan
                <select @change=${(e) => { this._outagePlan = e.target.value; }}>
                  <option value="">Just outage mode</option>
                  ${this._s.plan.plans.map((pl) => html`<option value=${pl.id} ?selected=${this._outagePlan === pl.id}>${pl.title}</option>`)}
                </select></label>`
            : nothing}
          <button class="primary danger" @click=${() => this._confirm("Start outage mode now?", () => this._apply("outage.start", { plan_id: this._outagePlan || null }, "Outage mode started"))}>
            <ha-icon icon="mdi:power-plug-off"></ha-icon>Start outage mode</button>
        </div>
        ${outage.log?.length ? this._outageLog(outage) : nothing}`;
    }
    const quick = this._s.items.filter((i) => ["water", "food", "pet"].includes(i.category) && !i.linked_entity);
    return html`
      <div class="grid hero-grid">
        <div class="card hero">
          ${this._gauge(Math.min(1, (o.elapsed_days || 0) / Math.max(o.days_left || 1, 0.1)), "warn",
            html`<div class="gauge-num">Day ${o.day}</div><div class="gauge-sub">${fmt(o.days_left)} days of supplies</div>`)}
          <div class="hero-text">
            <div class="status-line warn">Outage in progress</div>
            <p>Started ${new Date(o.started).toLocaleString()}</p>
            <button class="primary" @click=${() => this._confirm("End outage mode?", () => this._apply("outage.end", {}, "Outage mode ended"))}>
              <ha-icon icon="mdi:power-plug"></ha-icon>End outage</button>
          </div>
        </div>
        <div class="card">
          <h3>Today's routine</h3>
          <ul class="checklist">
            <li>Water: <b>${fmt((water?.daily || 3 * people) / people, 1)} L per person</b> (${fmt(water?.daily, 1)} L total)</li>
            <li>Eat fridge food first, then the freezer, then long-life stock</li>
            <li>Keep the fridge and freezer shut (freezer ~48 h when full)</li>
            <li>Charge phones from power banks one at a time; use low-power mode</li>
            <li>Radio news at set times; check on neighbours</li>
            <li>Stoves and heaters only with ventilation - never barbecues indoors</li>
            ${this._s.household.people.flatMap((p) => (p.staples || []).map((st) => html`<li><b>${p.name}:</b> ${st.name} - ${fmt(st.per_day)} ${st.unit || ""} a day${st.water_l_per_day ? ` (+${fmt(st.water_l_per_day)} L water)` : ""}</li>`))}
            ${this._s.household.people.filter((p) => p.selective).map((p) => html`<li><b>${p.name}</b> eats: ${this._eatsList(p).join(", ") || "nothing marked yet"}</li>`)}
            ${(this._r.vehicles || []).map((v) => html`<li><b>${v.name}</b> (${fmt(v.level, 0)}%): ${v.v2l
              ? `can run the fridge/freezer via V2L - set its discharge limit to ${fmt(v.reserve_pct, 0)}%`
              : "charge phones and power banks from its USB/12 V sockets while it's on"}; keep ${fmt(v.reserve_pct, 0)}% for driving</li>`)}
            ${this._s.household.pets.length ? html`<li>Pets: food, water and a warm spot</li>` : nothing}
          </ul>
        </div>
      </div>
      ${this._outagePlanCard(o)}
      <div class="card">
        <h3>Log what you use</h3>
        <div class="req-list">${quick.map((i) => html`<div class="item compact">
            <div class="item-main"><div class="item-name">${i.name}</div></div>
            <div class="qty">${fmt(i.batches.reduce((a, b) => a + Number(b.qty), 0))} <span class="muted">${i.unit}</span></div>
            <button @click=${() => this._apply("item.adjust", { id: i.id, delta: -1 }).then(() => this._apply("outage.log", { text: `Used 1 ${i.unit} of ${i.name}` }))}>
              <ha-icon icon="mdi:minus"></ha-icon>Use 1</button>
          </div>`)}</div>
      </div>
      ${this._outageLog(outage, true)}`;
  }

  _outagePlanCard(o) {
    const plan = this._s.plan;
    const active = (plan.plans || []).find((p) => p.id === o.plan_id);
    const rally = this._rallyPlaces(plan);
    const times = this._checkinTimes(plan.muster?.checkins);
    return html`<div class="card">
      <div class="row wrap gap">
        <h3 class="grow"><ha-icon icon=${this._planIcon(active?.type)}></ha-icon> ${active ? active.title : "Our plan"}</h3>
        <select @change=${(e) => this._apply("outage.plan", { plan_id: e.target.value || null })}>
          <option value="">No plan</option>
          ${(plan.plans || []).map((pl) => html`<option value=${pl.id} ?selected=${pl.id === o.plan_id}>${pl.title}</option>`)}
        </select>
        <button @click=${() => this._sendPlan(o.plan_id)}><ha-icon icon="mdi:cellphone-message"></ha-icon>Send to phones</button>
      </div>
      ${active
        ? html`${active.steps.map((st) => html`<label class="check plan-step">
              <input type="checkbox" .checked=${(o.done || []).includes(st.id)} @change=${(e) => this._apply("outage.step", { step_id: st.id, done: e.target.checked })} />
              <span>${st.after_hours ? html`<span class=${(o.steps_due || []).some((d) => d.id === st.id) ? "pill due" : "pill"}>${this._hours(st.after_hours)}</span> ` : nothing}<b>${this._whoLabel(st.who, plan)}:</b> ${st.do}${st.where ? html` <span class="muted">(${st.where})</span>` : nothing}${st.when ? html` <span class="muted">· ${st.when}</span>` : nothing}
                ${st.fallbacks?.length ? html`<br /><span class="muted small">If not: ${st.fallbacks.map((f, i) => `${String.fromCharCode(97 + i)}) ${f}`).join("  ")}</span>` : nothing}</span>
            </label>`)}
            ${o.next_step ? html`<p class="small muted">Next: <b>${o.next_step.do}</b> at ${new Date(o.next_step.at).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}. Phones get a notification then.</p>` : nothing}
            ${(active.do_not || []).map((d) => html`<div class="small warn-text">✗ ${d}</div>`)}`
        : html`<p class="muted small">Pick an action plan to follow its steps here.</p>`}
      <div class="muster-summary small">
        ${plan.muster?.stay_put ? html`<div><b>${plan.muster.stay_put}</b></div>` : nothing}
        ${rally.length ? html`<div>Meet: ${rally.map((p) => p.name).join(" → ")}</div>` : nothing}
        ${times.length ? html`<div>Check-ins: ${times.join(" · ")}</div>` : nothing}
      </div>
    </div>`;
  }

  async _sendPlan(planId) {
    try {
      await this.hass.callService("readiness", "send_plan", planId ? { plan: planId } : {});
      this._notify("Sent to phones");
    } catch (err) {
      this._notify(err.message || String(err));
    }
  }

  _outageLog(outage, editable) {
    return html`<div class="card">
      <h3>Log</h3>
      ${editable
        ? html`<form class="row gap add-row" @submit=${(e) => { e.preventDefault(); const inp = e.target.querySelector("input"); if (inp.value.trim()) { this._apply("outage.log", { text: inp.value.trim() }); inp.value = ""; } }}>
            <input class="grow" placeholder="What happened? (e.g. water back on, checked on neighbour)" />
            <button type="submit">Add</button></form>`
        : nothing}
      <ul class="log">${[...(outage.log || [])].reverse().map((l) => html`<li><span class="muted">${new Date(l.at).toLocaleString()}</span> ${l.text}</li>`)}</ul>
    </div>`;
  }

  // ------------------------------------------------------------------ dialog

  _confirm(text, fn) {
    this._dialog = { type: "confirm", text, fn };
  }

  _renderDialog() {
    const d = this._dialog;
    let body;
    if (d.type === "item") body = this._itemDialog(d);
    else if (d.type === "kit") body = this._kitDialog(d);
    else if (d.type === "task") body = this._taskDialog(d);
    else if (d.type === "link") body = this._linkDialog(d);
    else if (d.type === "scan") body = this._scanDialog(d);
    else if (d.type === "assign") body = this._assignDialog(d);
    else if (d.type === "sheets") body = this._sheetsDialog(d);
    else if (d.type === "preview") body = this._previewDialog(d);
    else if (d.type === "confirm")
      body = html`<h2>${d.text}</h2><div class="dialog-actions"><span class="grow"></span>
        <button @click=${() => (this._dialog = null)}>Cancel</button>
        <button class="primary" @click=${async () => { this._dialog = null; await d.fn(); }}>Yes</button></div>`;
    return html`<div class="scrim" @click=${(e) => { if (e.target === e.currentTarget) this._closeDialog(); }}>
      <div class="dialog dlg-${d.type}" role="dialog">${body}</div></div>`;
  }

  // ------------------------------------------------------------------ styles

  static styles = css`
    :host {
      --rd-ok: var(--success-color, #2e9d5b);
      --rd-warn: var(--warning-color, #f0a202);
      --rd-bad: var(--error-color, #d64541);
      --rd-radius: var(--ha-card-border-radius, 12px);
      --rd-card: var(--card-background-color, #fff);
      --rd-text: var(--primary-text-color, #111);
      --rd-muted: var(--secondary-text-color, #666);
      --rd-line: var(--divider-color, rgba(0, 0, 0, 0.12));
      --rd-accent: var(--primary-color, #166e5a);
      display: flex;
      flex-direction: column;
      /* ha-panel-custom has no height, so fill the viewport: .content is then the
         scroller, keeping the header and tabs in place and the save bar sticky */
      height: 100vh;
      height: 100dvh;
      background: var(--primary-background-color, #f5f5f5);
      color: var(--rd-text);
      font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
    }
    .loading { display: flex; gap: 12px; align-items: center; justify-content: center; height: 100%; color: var(--rd-muted); }
    .toolbar {
      display: flex; align-items: center; gap: 8px; height: var(--header-height, 56px); padding: 0 16px;
      background: var(--app-header-background-color, var(--rd-card)); color: var(--app-header-text-color, var(--rd-text));
      border-bottom: 1px solid var(--app-header-border-bottom, var(--rd-line)); flex-shrink: 0;
    }
    .toolbar .title { display: flex; gap: 8px; align-items: center; font-size: 20px; flex: 1; }
    .tabs {
      display: flex; gap: 4px; padding: 8px 16px 0; overflow-x: auto; scrollbar-width: none; flex-shrink: 0;
      background: var(--app-header-background-color, var(--rd-card)); border-bottom: 1px solid var(--rd-line);
    }
    .tabs::-webkit-scrollbar { display: none; }
    .tab {
      display: flex; gap: 6px; align-items: center; border: 0; background: none; color: var(--rd-muted);
      padding: 10px 12px; border-bottom: 3px solid transparent; border-radius: 0; white-space: nowrap; font-size: 14px;
    }
    .tab.active { color: var(--rd-accent); border-bottom-color: var(--rd-accent); }
    .tab ha-icon { --mdc-icon-size: 18px; }
    .content { flex: 1; overflow-y: auto; }
    .inner { max-width: 1100px; margin: 0 auto; padding: 16px; display: flex; flex-direction: column; gap: 16px; }
    h2 { margin: 0 0 8px; font-size: 20px; font-weight: 500; }
    h3 { margin: 0 0 10px; font-size: 16px; font-weight: 500; }
    h3.section { margin: 8px 0 -6px; display: flex; gap: 8px; align-items: center; color: var(--rd-muted); }
    h4 { margin: 16px 0 6px; font-size: 14px; font-weight: 500; }
    p { margin: 6px 0; }
    a { color: var(--rd-accent); }
    .card { background: var(--rd-card); border-radius: var(--rd-radius); padding: 16px; box-shadow: var(--ha-card-box-shadow, none); border: 1px solid var(--rd-line); }
    .card.flush { padding: 0; }
    .grid { display: grid; gap: 16px; }
    .hero-grid { grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); }
    .grid.two { grid-template-columns: 1fr 1fr; }
    .hero { display: flex; gap: 24px; align-items: center; }
    .hero.empty { flex-direction: column; text-align: center; padding: 40px 24px; }
    .hero.empty p { max-width: 560px; color: var(--rd-muted); }
    .big { --mdc-icon-size: 56px; color: var(--rd-accent); }
    .hero-text { flex: 1; min-width: 0; }
    .status-line { font-size: 20px; font-weight: 500; }
    .status-line.ok { color: var(--rd-ok); } .status-line.warn { color: var(--rd-warn); } .status-line.bad { color: var(--rd-bad); }
    .warn-text { color: var(--rd-warn); }
    .gauge { position: relative; width: 150px; height: 150px; flex-shrink: 0; }
    .gauge svg { width: 100%; height: 100%; }
    .gauge-bg { fill: none; stroke: var(--rd-line); stroke-width: 10; }
    .gauge-fg { fill: none; stroke-width: 10; stroke-linecap: round; transition: stroke-dasharray 0.6s ease; }
    .gauge-fg.ok { stroke: var(--rd-ok); } .gauge-fg.warn { stroke: var(--rd-warn); } .gauge-fg.bad { stroke: var(--rd-bad); }
    .gauge-inner { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }
    .gauge-num { font-size: 34px; font-weight: 600; line-height: 1; }
    .gauge-sub { color: var(--rd-muted); font-size: 13px; margin-top: 4px; }
    .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 12px; }
    .tile {
      text-align: left; background: var(--rd-card); border: 1px solid var(--rd-line); border-radius: var(--rd-radius);
      padding: 12px; display: flex; flex-direction: column; gap: 4px; color: var(--rd-text); cursor: pointer;
    }
    .tile:hover { border-color: var(--rd-accent); }
    .tile-top { display: flex; justify-content: space-between; align-items: center; color: var(--rd-muted); }
    .tile.ok .tile-top ha-icon { color: var(--rd-ok); } .tile.warn .tile-top ha-icon { color: var(--rd-warn); } .tile.bad .tile-top ha-icon { color: var(--rd-bad); }
    .tile-value { font-size: 22px; font-weight: 600; }
    .tile-label { color: var(--rd-muted); font-size: 13px; }
    .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--rd-accent); display: inline-block; margin-left: 6px; vertical-align: middle; }
    .bar-wrap { display: flex; align-items: center; gap: 8px; min-width: 90px; }
    .bar { flex: 1; height: 6px; background: var(--rd-line); border-radius: 3px; overflow: hidden; }
    .bar-fill { height: 100%; border-radius: 3px; transition: width 0.4s ease; background: var(--rd-muted); }
    .bar-fill.ok { background: var(--rd-ok); } .bar-fill.warn { background: var(--rd-warn); } .bar-fill.bad { background: var(--rd-bad); }
    .bar-label { font-size: 12px; color: var(--rd-muted); min-width: 32px; text-align: right; }
    .actions, .list, .log, .checklist { list-style: none; margin: 0; padding: 0; }
    .actions li { display: flex; gap: 10px; align-items: center; padding: 8px 0; border-bottom: 1px solid var(--rd-line); cursor: pointer; }
    .actions li:last-child, .list li:last-child { border-bottom: 0; }
    .actions li span { flex: 1; }
    .actions ha-icon.bad { color: var(--rd-bad); } .actions ha-icon.warn, ha-icon.warn { color: var(--rd-warn); }
    .chev { color: var(--rd-muted); }
    .list li { display: flex; gap: 8px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--rd-line); }
    .log li { padding: 6px 0; border-bottom: 1px solid var(--rd-line); }
    .checklist li { padding: 6px 0 6px 22px; position: relative; }
    .checklist li::before { content: "•"; position: absolute; left: 6px; color: var(--rd-accent); }
    .kit-row { display: flex; gap: 10px; align-items: center; padding: 8px 0; cursor: pointer; }
    .kit-row .bar-wrap { width: 140px; }
    .chip { font-size: 12px; padding: 2px 8px; border-radius: 10px; background: var(--rd-line); white-space: nowrap; }
    .chip.ok { background: color-mix(in srgb, var(--rd-ok) 18%, transparent); color: var(--rd-ok); }
    .chip.warn { background: color-mix(in srgb, var(--rd-warn) 20%, transparent); color: var(--rd-warn); }
    .chip.bad { background: color-mix(in srgb, var(--rd-bad) 18%, transparent); color: var(--rd-bad); }
    .chip.muted { opacity: 0.6; }
    .chips { display: flex; gap: 6px; flex-wrap: wrap; }
    .chip-btn { display: inline-flex; gap: 4px; align-items: center; border-radius: 16px; padding: 4px 10px; font-size: 13px; }
    .chip-btn ha-icon { --mdc-icon-size: 16px; }
    .chip-btn.active { background: var(--rd-accent); color: var(--text-primary-color, #fff); border-color: var(--rd-accent); }
    .muted { color: var(--rd-muted); } .small { font-size: 12px; }
    .row { display: flex; align-items: center; } .row.wrap { flex-wrap: wrap; } .gap { gap: 8px; } .col { display: flex; flex-direction: column; }
    .grow { flex: 1; min-width: 0; }
    .req-list { display: flex; flex-direction: column; }
    .req { display: flex; gap: 16px; align-items: center; padding: 8px 0; border-bottom: 1px solid var(--rd-line); }
    .req:last-child { border-bottom: 0; }
    .req.off_season { opacity: 0.55; }
    .req-main { flex: 1; min-width: 0; }
    .req-side { width: 200px; display: flex; flex-direction: column; gap: 4px; align-items: stretch; }
    .req-have { text-align: right; font-size: 14px; }
    .item { display: flex; align-items: center; gap: 10px; padding: 10px 16px; border-bottom: 1px solid var(--rd-line); }
    .item:last-child { border-bottom: 0; }
    .item.compact { padding: 8px 0; }
    .item-main { flex: 1; min-width: 0; cursor: pointer; }
    .item-name { font-weight: 500; overflow: hidden; text-overflow: ellipsis; }
    .stepper { display: flex; align-items: center; gap: 4px; }
    .qty { min-width: 64px; text-align: center; font-variant-numeric: tabular-nums; }
    ha-icon.tiny { --mdc-icon-size: 14px; vertical-align: -2px; }
    button {
      font: inherit; font-size: 14px; display: inline-flex; gap: 6px; align-items: center; justify-content: center;
      padding: 7px 14px; border-radius: 18px; border: 1px solid var(--rd-line); background: var(--rd-card); color: var(--rd-text); cursor: pointer;
    }
    button:hover { border-color: var(--rd-accent); }
    button ha-icon { --mdc-icon-size: 18px; }
    button.primary { background: var(--rd-accent); border-color: var(--rd-accent); color: var(--text-primary-color, #fff); }
    button.primary.danger, .pill.danger { background: var(--rd-bad); border-color: var(--rd-bad); color: #fff; }
    button.primary:disabled { opacity: 0.5; cursor: default; }
    button.icon { padding: 6px; border-radius: 50%; }
    button.icon.subtle { border-color: transparent; background: none; color: var(--rd-muted); }
    button.text { border: 0; background: none; color: var(--rd-accent); padding: 6px 4px; }
    button.danger-text { border: 0; background: none; color: var(--rd-bad); }
    .pill { padding: 4px 12px; }
    input, select, textarea {
      font: inherit; font-size: 14px; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--rd-line);
      background: var(--input-fill-color, var(--secondary-background-color, #f3f3f3)); color: var(--rd-text); min-width: 0; box-sizing: border-box;
    }
    input[type="number"] { width: 96px; }
    input.search { border-radius: 20px; padding: 9px 16px; }
    input.phone { width: 150px; } input.half { width: 40%; }
    input.date { width: 150px; } input.date.bad { border-color: var(--rd-bad); color: var(--rd-bad); }
    textarea { width: 100%; resize: vertical; }
    label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--rd-muted); }
    label input, label select, label textarea { color: var(--rd-text); width: 100%; }
    label.inline { flex-direction: row; align-items: center; gap: 6px; white-space: nowrap; }
    label.inline input { width: 72px; }
    .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 8px 0; }
    .form-grid.three { grid-template-columns: 2fr 1.2fr 1fr; }
    .form-grid.four { grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); }
    .span2 { grid-column: span 2; }
    .provides, .batches, .meds { display: flex; flex-direction: column; gap: 6px; }
    .provides select { flex: 1; }
    .unit { min-width: 40px; }
    .person { border-top: 1px solid var(--rd-line); padding: 12px 0 4px; }
    .person:first-of-type { border-top: 0; }
    .med { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; padding: 6px 8px; border-radius: 8px; background: var(--secondary-background-color, rgba(0,0,0,.03)); }
    .med input.grow { min-width: 140px; }
    .kit-head { display: flex; gap: 12px; align-items: center; cursor: pointer; }
    .kit-head .bar-wrap { width: 150px; }
    .kit-body { margin-top: 12px; border-top: 1px solid var(--rd-line); padding-top: 8px; }
    .check-row { display: flex; gap: 8px; align-items: center; padding: 4px 0; border-bottom: 1px solid var(--rd-line); }
    .check-row.off { opacity: 0.5; }
    .check { flex-direction: row; align-items: center; gap: 10px; flex: 1; color: var(--rd-text); font-size: 14px; cursor: pointer; }
    .check input { width: 20px; height: 20px; accent-color: var(--rd-accent); }
    .add-row { margin-top: 8px; }
    .tab { position: relative; }
    .badge { background: var(--rd-warn); color: #fff; border-radius: 9px; font-size: 11px; padding: 0 6px; line-height: 17px; }
    .tosort { border-color: var(--rd-warn); }
    .tosort h3 { display: flex; gap: 8px; align-items: center; }
    .sort-row { display: flex; gap: 12px; align-items: center; padding: 10px 0; border-top: 1px solid var(--rd-line); flex-wrap: wrap; }
    .sort-main { min-width: 180px; }
    .sort-actions { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .thumb { width: 44px; height: 44px; border-radius: 8px; object-fit: contain; background: var(--secondary-background-color, #eee);
      display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
    .big-thumb { width: 72px; height: 72px; }
    .scanlog { list-style: none; margin: 8px 0 0; padding: 0; max-height: 40vh; overflow-y: auto; }
    .scanlog li { display: flex; gap: 8px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--rd-line); font-size: 14px; }
    .scanlog li.ok ha-icon { color: var(--rd-ok); }
    .scanlog li.warn ha-icon { color: var(--rd-warn); }
    .scanlog li.bad ha-icon { color: var(--rd-bad); }
    .scan-video { width: 100%; max-height: 40vh; border-radius: 12px; background: #000; margin-top: 8px; }
    .batch-label { margin-top: 6px; }
    .textlist { display: flex; flex-direction: column; gap: 4px; margin: 4px 0; }
    .bullet { color: var(--rd-muted); min-width: 18px; text-align: right; }
    .step, .place-row { display: flex; gap: 10px; align-items: flex-start; padding: 10px 0; border-top: 1px solid var(--rd-line); }
    .step-num { background: var(--rd-accent); color: var(--text-primary-color, #fff); border-radius: 50%; width: 24px; height: 24px;
      display: flex; align-items: center; justify-content: center; font-size: 13px; flex-shrink: 0; margin-top: 18px; }
    .plan-card { border: 1px solid var(--rd-line); border-radius: var(--rd-radius); padding: 10px 12px; margin-top: 8px; }
    .plan-card.open { border-color: var(--rd-accent); }
    .muster { border-color: var(--rd-accent); }
    .muster h3 { display: flex; gap: 8px; align-items: center; }
    .number-row { margin-bottom: 6px; }
    .num-row { display: grid; grid-template-columns: minmax(0, 1.3fr) 140px minmax(0, 1fr) auto; gap: 8px; align-items: center; margin-bottom: 8px; }
    .num-row .nr-label { font-weight: 600; }
    .inline-label { flex-direction: row; align-items: center; gap: 8px; margin-top: 6px; }
    .plan-pick { max-width: 320px; width: 100%; text-align: left; }
    .plan-step { flex-direction: row; align-items: flex-start; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--rd-line); color: var(--rd-text); font-size: 14px; }
    .plan-step input { width: 20px; height: 20px; margin-top: 2px; accent-color: var(--rd-accent); flex-shrink: 0; }
    .pill { display: inline-block; font-size: 11px; line-height: 18px; padding: 0 7px; border-radius: 9px; border: 1px solid var(--rd-line); color: var(--rd-muted); }
    .pill.due { background: var(--rd-warn); border-color: var(--rd-warn); color: #fff; }
    .muster-summary { margin-top: 10px; padding: 8px 10px; border-radius: 8px; background: var(--secondary-background-color, rgba(0,0,0,.04)); }
    .seg { display: inline-flex; border: 1px solid var(--rd-line); border-radius: 18px; overflow: hidden; }
    .seg-btn { border: 0; border-radius: 0; padding: 6px 14px; }
    .seg-btn.active { background: var(--rd-accent); color: var(--text-primary-color, #fff); }
    .req { flex-wrap: wrap; }
    .per-person { flex-basis: 100%; display: flex; flex-direction: column; gap: 4px; padding: 2px 0 2px 12px; border-left: 2px solid var(--rd-line); }
    .pp { display: flex; align-items: center; gap: 8px; font-size: 13px; }
    .pp ha-icon { --mdc-icon-size: 16px; color: var(--rd-muted); }
    .pp-name { min-width: 64px; }
    .pp-items { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .pp .bar-wrap { width: 150px; flex-shrink: 0; }
    .eaters { white-space: nowrap; }
    .person-opts { margin: 4px 0 8px; }
    .device-row { margin-bottom: 6px; }
    .inline-check { flex-direction: row; align-items: center; gap: 8px; color: var(--rd-text); font-size: 14px; }
    .inline-check input { width: 18px; height: 18px; accent-color: var(--rd-accent); }
    input.unit-in { width: 90px; }
    .dialog-actions { display: flex; gap: 8px; align-items: center; margin-top: 16px; flex-wrap: wrap; }
    .dialog.dlg-preview { width: min(900px, 100%); height: 90dvh; display: flex; flex-direction: column; gap: 8px; overflow: hidden; }
    .preview-bar { flex-wrap: wrap; }
    a.button { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 18px; text-decoration: none; font: inherit; font-size: 14px;
      background: var(--rd-accent); color: var(--text-primary-color, #fff); }
    .preview-bar h2 { margin: 0; font-size: 18px; }
    iframe.preview-frame { flex: 1; min-height: 0; width: 100%; border: 1px solid var(--rd-line); border-radius: 8px; background: #fff; color-scheme: light; }
    .savebar {
      position: sticky; top: 0; z-index: 2; display: flex; gap: 8px; align-items: center; padding: 10px 16px;
      background: var(--rd-card); border: 1px solid var(--rd-accent); border-radius: var(--rd-radius); box-shadow: 0 4px 12px rgba(0,0,0,.12);
    }
    .callout { display: flex; gap: 16px; align-items: center; }
    .callout > ha-icon { --mdc-icon-size: 36px; color: var(--rd-accent); }
    details summary { cursor: pointer; color: var(--rd-accent); margin: 8px 0; }
    .sources ul { margin: 4px 0; padding-left: 20px; }
    .empty-small { display: flex; flex-direction: column; align-items: center; gap: 8px; text-align: center; }
    .scrim { position: fixed; inset: 0; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; z-index: 10; padding: 16px; }
    .dialog { background: var(--rd-card); border-radius: 16px; padding: 20px; width: min(600px, 100%); max-height: 90vh; overflow-y: auto; box-sizing: border-box; }
    .toast {
      position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%); background: #323232; color: #fff;
      padding: 10px 18px; border-radius: 8px; z-index: 20; box-shadow: 0 4px 12px rgba(0,0,0,.3); max-width: 90vw;
    }
    code { font-size: 12px; background: var(--rd-line); padding: 1px 4px; border-radius: 4px; }
    @media (max-width: 800px) {
      .hero-grid, .grid.two { grid-template-columns: 1fr; }
      .hero { flex-direction: column; text-align: center; }
      .req-side { width: 120px; }
      .pp .bar-wrap { width: 90px; }
      .pp-items { display: none; }
      .form-grid, .form-grid.three { grid-template-columns: 1fr; }
      .span2 { grid-column: auto; }
      .kit-head .bar-wrap, .kit-row .bar-wrap { width: 80px; }
      .callout { flex-direction: column; align-items: stretch; text-align: left; }
      .num-row { grid-template-columns: minmax(0, 1fr) 130px auto; padding-bottom: 8px; border-bottom: 1px solid var(--rd-line); }
      .num-row .nr-addr { grid-column: 1 / -1; grid-row: 2; }
      .callout > ha-icon { align-self: center; }
      .callout .col button { width: 100%; justify-content: center; }
      .dialog.dlg-preview { height: 100dvh; max-height: 100dvh; width: 100%; border-radius: 0; box-sizing: border-box;
        padding: calc(env(safe-area-inset-top, 0px) + 12px) 12px calc(env(safe-area-inset-bottom, 0px) + 12px); }
      .scrim:has(.dialog.dlg-preview) { padding: 0; }
      .preview-bar h2 { font-size: 15px; flex-basis: 100%; }
      .inner { padding: 12px; }
      .tab span { display: none; }
      .tab.active span { display: inline; }
    }
  `;
}

if (!customElements.get("readiness-panel")) customElements.define("readiness-panel", ReadinessPanel);
