/*
 * Shop parcels card for Home Assistant.
 * Served by the shop_app integration; no build step, no external libraries.
 *
 *   type: custom:shop-parcels-card
 *   entity: sensor.shop_..._active_parcels      # required
 *   recent_entity: sensor.shop_..._recent_parcels  # optional, guessed from entity
 *   title: Parcels
 *   show_map: true
 *   show_recent: true
 *   max_recent: 10
 */

const CARD_VERSION = "0.3.0";
const STEPS = ["PREPARING", "LABEL_CREATED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "COMPLETE"];
const STEP_LABELS = {
  PREPARING: "Preparing",
  LABEL_CREATED: "Label created",
  IN_TRANSIT: "In transit",
  OUT_FOR_DELIVERY: "Out for delivery",
  COMPLETE: "Delivered",
};

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : null);

function tone(p) {
  if (p.exceptions && p.exceptions.length) return "problem";
  if (p.status === "DELIVERED" || p.step === "COMPLETE") return "done";
  if (p.step === "OUT_FOR_DELIVERY") return "soon";
  if (p.status === "READY_FOR_PICK_UP") return "soon";
  if (p.step === "IN_TRANSIT") return "moving";
  return "idle";
}

function statusText(p) {
  if (p.exceptions && p.exceptions.length) return p.exceptions[0];
  if (p.status === "READY_FOR_PICK_UP") return "Ready for pickup";
  if (p.status === "DELIVERED") return "Delivered";
  const text = p.step_name || STEP_LABELS[p.step] || (p.status ? p.status.replace(/_/g, " ").toLowerCase() : "Unknown");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

class ShopParcelsCard extends HTMLElement {
  constructor() {
    super();
    this._tab = "active";
    this._open = new Set();
    this._last = {};
    this.attachShadow({ mode: "open" });
  }

  static getStubConfig(hass) {
    const id = Object.keys(hass.states).find(
      (e) => e.startsWith("sensor.") && e.endsWith("_active_parcels") && Array.isArray(hass.states[e].attributes.parcels)
    );
    return { entity: id || "", show_map: true, show_recent: true };
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { domain: "sensor", integration: "shop_app" } } },
        { name: "recent_entity", selector: { entity: { domain: "sensor", integration: "shop_app" } } },
        { name: "title", selector: { text: {} } },
        {
          type: "grid",
          name: "",
          schema: [
            { name: "show_map", selector: { boolean: {} } },
            { name: "show_recent", selector: { boolean: {} } },
            { name: "show_refresh", selector: { boolean: {} } },
            { name: "max_recent", selector: { number: { min: 1, max: 30, mode: "box" } } },
          ],
        },
      ],
      computeLabel: (s) =>
        ({
          entity: "Active parcels sensor",
          recent_entity: "Recent parcels sensor (optional)",
          title: "Title",
          show_map: "Show map",
          show_recent: "Show recent tab",
          show_refresh: "Show refresh button",
          max_recent: "Recent parcels to show",
        })[s.name],
    };
  }

  setConfig(config) {
    if (!config || !config.entity) throw new Error("Set `entity` to the Shop 'Active parcels' sensor");
    this._config = { title: "Parcels", show_map: true, show_recent: true, show_refresh: true, max_recent: 10, ...config };
    if (!this._config.recent_entity && this._config.entity.endsWith("_active_parcels")) {
      this._config.recent_entity = this._config.entity.replace(/_active_parcels$/, "_recent_parcels");
    }
    this._last = {};
    this._build();
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  set hass(hass) {
    this._hass = hass;
    if (this._map) this._map.hass = hass;
    const c = this._config;
    if (!c) return;
    const a = hass.states[c.entity];
    const r = c.recent_entity ? hass.states[c.recent_entity] : undefined;
    const pins = this._pins(hass);
    const key = pins.map((p) => p.entity_id).join(",");
    if (a === this._last.a && r === this._last.r && key === this._last.pins) return;
    this._last = { a, r, pins: key };
    this._render();
  }

  _pins(hass) {
    return Object.values(hass.states).filter(
      (s) => s.entity_id.startsWith("geo_location.") && s.attributes.source === "shop_app"
    );
  }

  _build() {
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        <div class="head">
          <div class="titlebox"><div class="title"></div><div class="updated"></div></div>
          <div class="tools">
            <div class="tabs"></div>
            <button class="refresh" title="Check Shop now" aria-label="Check Shop now" hidden>
              <ha-icon icon="mdi:refresh"></ha-icon>
            </button>
          </div>
        </div>
        <div class="map" hidden></div>
        <div class="list"></div>
      </ha-card>`;
    const root = this.shadowRoot;
    root.querySelector(".refresh").addEventListener("click", () => this._refresh());
    root.querySelector(".tabs").addEventListener("click", (e) => {
      const t = e.target.closest("[data-tab]");
      if (!t) return;
      this._tab = t.dataset.tab;
      this._render();
    });
    root.querySelector(".list").addEventListener("click", (e) => this._onClick(e));
    root.querySelector(".list").addEventListener("toggle", (e) => {
      const d = e.target.closest("details[data-id]");
      if (!d) return;
      d.open ? this._open.add(d.dataset.id) : this._open.delete(d.dataset.id);
    }, true);
    this._map = undefined;
    this._mapPromise = undefined;
  }

  connectedCallback() {
    // Keep "Updated 5 min ago" current between state changes.
    this._tick = setInterval(() => this._renderUpdated(), 60000);
  }

  disconnectedCallback() {
    clearInterval(this._tick);
  }

  async _refresh() {
    const btn = this.shadowRoot.querySelector(".refresh");
    if (!this._hass || btn.classList.contains("busy")) return;
    btn.classList.add("busy");
    btn.classList.remove("failed");
    try {
      await this._hass.callService("shop_app", "refresh", {});
    } catch (err) {
      btn.classList.add("failed");
      btn.title = `Refresh failed: ${err && err.message ? err.message : err}`;
    } finally {
      btn.classList.remove("busy");
    }
  }

  _renderUpdated() {
    const el = this.shadowRoot && this.shadowRoot.querySelector(".updated");
    if (!el || !this._hass || !this._config) return;
    const s = this._hass.states[this._config.entity];
    const iso = s && s.attributes.last_update;
    if (!iso) {
      el.textContent = "";
      return;
    }
    const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
    const ago = mins < 1 ? "just now" : mins < 60 ? `${mins} min ago` : `${Math.round(mins / 60)} h ago`;
    const every = s.attributes.update_interval_minutes;
    el.textContent = `Updated ${ago}${every ? ` · checks every ${every} min` : ""}`;
  }

  async _ensureMap() {
    if (this._map || this._mapPromise) return this._mapPromise;
    this._mapPromise = (async () => {
      const helpers = await window.loadCardHelpers();
      const el = await helpers.createCardElement({
        type: "map",
        geo_location_sources: ["shop_app"],
        entities: [{ entity: "zone.home" }],
        aspect_ratio: "16:9",
        default_zoom: 9,
        auto_fit: true,
      });
      el.hass = this._hass;
      this._map = el;
      this.shadowRoot.querySelector(".map").appendChild(el);
    })();
    return this._mapPromise;
  }

  _onClick(e) {
    const copy = e.target.closest("[data-copy]");
    if (copy) {
      e.preventDefault();
      navigator.clipboard?.writeText(copy.dataset.copy).then(() => {
        copy.classList.add("copied");
        setTimeout(() => copy.classList.remove("copied"), 1200);
      });
      return;
    }
    const pin = e.target.closest("[data-pin]");
    if (pin) {
      e.preventDefault();
      this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: pin.dataset.pin } }));
    }
  }

  _render() {
    const c = this._config;
    const hass = this._hass;
    const root = this.shadowRoot;
    if (!hass || !root.querySelector(".list")) return;
    const a = hass.states[c.entity];
    const r = c.recent_entity ? hass.states[c.recent_entity] : undefined;
    const active = (a && a.attributes.parcels) || [];
    const recent = ((r && r.attributes.parcels) || []).slice(0, c.max_recent);
    const showRecent = c.show_recent && r;
    if (!showRecent) this._tab = "active";

    root.querySelector(".title").textContent = c.title;
    root.querySelector(".refresh").hidden = !c.show_refresh;
    this._renderUpdated();
    root.querySelector(".tabs").innerHTML = showRecent
      ? `<button data-tab="active" class="${this._tab === "active" ? "on" : ""}">On the way <span>${active.length}</span></button>
         <button data-tab="recent" class="${this._tab === "recent" ? "on" : ""}">Recent <span>${recent.length}</span></button>`
      : `<span class="count">${active.length} on the way</span>`;

    const pins = this._pins(hass);
    const pinByParcel = Object.fromEntries(pins.map((s) => [s.attributes.parcel_id, s.entity_id]));
    const mapBox = root.querySelector(".map");
    const wantMap = c.show_map && this._tab === "active" && pins.length > 0;
    mapBox.hidden = !wantMap;
    if (wantMap) this._ensureMap();

    const list = root.querySelector(".list");
    if (!a) {
      list.innerHTML = `<div class="empty warn">Entity <code>${esc(c.entity)}</code> not found.</div>`;
      return;
    }
    if (a.state === "unavailable") {
      list.innerHTML = `<div class="empty warn">Shop is unavailable. Check the integration (the session may need a new cookie).</div>`;
      return;
    }
    const items = this._tab === "recent" ? recent : active;
    list.innerHTML = items.length
      ? items.map((p) => this._parcel(p, pinByParcel[p.id])).join("")
      : `<div class="empty"><ha-icon icon="mdi:package-variant"></ha-icon><div>${
          this._tab === "recent" ? "No recent parcels." : "Nothing on the way."
        }</div></div>`;
  }

  _parcel(p, pinEntity) {
    const t = tone(p);
    const img = safeUrl(p.image) || safeUrl(p.carrier_logo);
    const sub = [p.seller && p.seller !== p.name ? p.seller : null, p.carrier].filter(Boolean).join(" · ");
    const idx = p.step ? STEPS.indexOf(p.step) : p.status === "DELIVERED" ? 4 : -1;
    const when =
      p.status === "DELIVERED" && p.delivered_at
        ? `Delivered ${this._fmt(p.delivered_at)}`
        : p.eta || "";
    const track = safeUrl(p.tracking_url);
    const shop = safeUrl(p.url);
    const events = p.events || [];
    const hasDetail = p.tracking_code || track || shop || events.length || pinEntity;

    const stepper =
      idx >= 0
        ? `<div class="steps ${t}" title="${esc(STEP_LABELS[STEPS[idx]] || "")}">${STEPS.map(
            (_, i) => `<i class="${i <= idx ? "on" : ""}"></i>`
          ).join("")}</div>`
        : "";

    const detail = hasDetail
      ? `<details data-id="${esc(p.id)}" ${this._open.has(p.id) ? "open" : ""}>
          <summary>Tracking details</summary>
          <div class="actions">
            ${p.tracking_code ? `<button class="chip" data-copy="${esc(p.tracking_code)}" title="Copy tracking number"><ha-icon icon="mdi:content-copy"></ha-icon>${esc(p.tracking_code)}</button>` : ""}
            ${track ? `<a class="chip" href="${esc(track)}" target="_blank" rel="noreferrer"><ha-icon icon="mdi:truck-fast-outline"></ha-icon>Track with ${esc(p.carrier || "carrier")}</a>` : ""}
            ${shop ? `<a class="chip" href="${esc(shop)}" target="_blank" rel="noreferrer"><ha-icon icon="mdi:shopping-outline"></ha-icon>Open in Shop</a>` : ""}
            ${pinEntity ? `<button class="chip" data-pin="${esc(pinEntity)}"><ha-icon icon="mdi:map-marker"></ha-icon>${esc(p.location_name || "Show on map")}</button>` : ""}
          </div>
          ${events.length ? `<ol class="timeline">${events.map((e, i) => `
            <li class="${i === 0 ? "latest" : ""}">
              <div class="ev">${esc(e.message || "")}</div>
              <div class="meta">${esc([e.time, e.location].filter(Boolean).join(" · "))}</div>
            </li>`).join("")}</ol>` : ""}
        </details>`
      : "";

    return `
      <div class="parcel ${t}">
        <div class="thumb">${img ? `<img src="${esc(img)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<ha-icon icon="mdi:package-variant-closed"></ha-icon>`}</div>
        <div class="body">
          <div class="row">
            <div class="name">${esc(p.name)}</div>
            <div class="badge ${t}">${esc(statusText(p))}</div>
          </div>
          ${sub ? `<div class="sub">${esc(sub)}</div>` : ""}
          ${stepper}
          ${when ? `<div class="when">${esc(when)}</div>` : ""}
          ${p.last_event && !events.length ? `<div class="last">${esc(p.last_event)}${p.last_event_time ? ` <span>· ${esc(p.last_event_time)}</span>` : ""}</div>` : ""}
          ${events.length ? `<div class="last">${esc(events[0].message || "")}${events[0].time ? ` <span>· ${esc(events[0].time)}</span>` : ""}</div>` : ""}
          ${detail}
        </div>
      </div>`;
  }

  _fmt(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    const lang = this._hass?.locale?.language || this._hass?.language || undefined;
    const today = new Date();
    const sameDay = d.toDateString() === today.toDateString();
    return sameDay
      ? `today ${d.toLocaleTimeString(lang, { hour: "numeric", minute: "2-digit" })}`
      : d.toLocaleDateString(lang, { month: "short", day: "numeric" });
  }
}

const STYLE = `
  :host { --ok: var(--success-color, #43a047); --soon: var(--warning-color, #ffa000);
          --bad: var(--error-color, #db4437); --move: var(--info-color, #039be5); }
  ha-card { overflow: hidden; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: 12px;
          padding: 16px 16px 8px; flex-wrap: wrap; }
  .title { font-size: 1.25rem; font-weight: 500; color: var(--primary-text-color); }
  .updated { font-size: 0.75rem; color: var(--secondary-text-color); margin-top: 2px; }
  .updated:empty { display: none; }
  .tools { display: flex; align-items: center; gap: 4px; }
  .refresh { border: 0; background: none; cursor: pointer; width: 36px; height: 36px; border-radius: 50%;
             display: grid; place-items: center; color: var(--secondary-text-color); padding: 0; }
  .refresh:hover { background: var(--secondary-background-color); color: var(--primary-text-color); }
  .refresh[hidden] { display: none; }
  .refresh.busy ha-icon { animation: spin 1s linear infinite; }
  .refresh.failed { color: var(--error-color, #db4437); }
  @keyframes spin { to { transform: rotate(360deg); } }
  .tabs { display: flex; gap: 4px; }
  .tabs button { font: inherit; font-size: 0.875rem; border: 0; cursor: pointer; padding: 6px 12px;
          border-radius: 16px; background: transparent; color: var(--secondary-text-color); }
  .tabs button.on { background: rgba(var(--rgb-primary-color, 3,169,244), 0.15); color: var(--primary-color); }
  .tabs span, .count { font-variant-numeric: tabular-nums; opacity: 0.8; }
  .count { font-size: 0.875rem; color: var(--secondary-text-color); }
  .map { margin: 0 16px 8px; border-radius: var(--ha-card-border-radius, 12px); overflow: hidden; }
  .map > * { --ha-card-box-shadow: none; --ha-card-border-width: 0; }
  .list { padding: 0 8px 8px; }
  .parcel { display: flex; gap: 12px; padding: 12px 8px; border-top: 1px solid var(--divider-color); }
  .parcel:first-child { border-top: 0; }
  .thumb { flex: 0 0 48px; height: 48px; border-radius: 10px; overflow: hidden; display: grid;
           place-items: center; background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .thumb img { width: 100%; height: 100%; object-fit: cover; }
  .body { flex: 1; min-width: 0; }
  .row { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
  .name { font-weight: 500; color: var(--primary-text-color); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badge { flex: none; font-size: 0.75rem; font-weight: 500; padding: 2px 8px; border-radius: 10px;
           background: var(--secondary-background-color); color: var(--secondary-text-color); max-width: 50%;
           overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badge.done { background: color-mix(in srgb, var(--ok) 18%, transparent); color: var(--ok); }
  .badge.soon { background: color-mix(in srgb, var(--soon) 20%, transparent); color: var(--soon); }
  .badge.problem { background: color-mix(in srgb, var(--bad) 18%, transparent); color: var(--bad); }
  .badge.moving { background: color-mix(in srgb, var(--move) 18%, transparent); color: var(--move); }
  .sub, .when, .last { font-size: 0.875rem; color: var(--secondary-text-color); margin-top: 2px; }
  .when { color: var(--primary-text-color); }
  .last span { opacity: 0.8; }
  .steps { display: grid; grid-template-columns: repeat(5, 1fr); gap: 3px; margin: 8px 0 6px; }
  .steps i { height: 4px; border-radius: 2px; background: var(--divider-color); }
  .steps i.on { background: var(--move); }
  .steps.done i.on { background: var(--ok); }
  .steps.soon i.on { background: var(--soon); }
  .steps.problem i.on { background: var(--bad); }
  details { margin-top: 6px; }
  summary { cursor: pointer; font-size: 0.875rem; color: var(--primary-color); list-style: none; }
  summary::-webkit-details-marker { display: none; }
  summary::before { content: "▸ "; }
  details[open] summary::before { content: "▾ "; }
  .actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
  .chip { font: inherit; font-size: 0.8125rem; display: inline-flex; align-items: center; gap: 4px;
          padding: 4px 10px; border-radius: 14px; border: 1px solid var(--divider-color); background: none;
          color: var(--primary-text-color); text-decoration: none; cursor: pointer; }
  .chip ha-icon { --mdc-icon-size: 16px; color: var(--secondary-text-color); }
  .chip.copied { border-color: var(--ok); color: var(--ok); }
  .timeline { list-style: none; margin: 4px 0 0; padding: 0 0 0 14px; border-left: 2px solid var(--divider-color); }
  .timeline li { position: relative; padding: 0 0 10px 8px; }
  .timeline li::before { content: ""; position: absolute; left: -20px; top: 5px; width: 8px; height: 8px;
          border-radius: 50%; background: var(--divider-color); border: 2px solid var(--card-background-color, #fff); }
  .timeline li.latest::before { background: var(--move); }
  .ev { font-size: 0.875rem; color: var(--primary-text-color); }
  .meta { font-size: 0.75rem; color: var(--secondary-text-color); }
  .empty { display: grid; justify-items: center; gap: 6px; padding: 24px 16px 28px; color: var(--secondary-text-color); }
  .empty ha-icon { --mdc-icon-size: 36px; opacity: 0.6; }
  .empty.warn { color: var(--error-color); }
`;

if (!customElements.get("shop-parcels-card")) {
  customElements.define("shop-parcels-card", ShopParcelsCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "shop-parcels-card",
    name: "Shop parcels",
    description: "Parcels from the Shop integration with tracking history and a map.",
    preview: false,
    documentationURL: "https://shop.com/orders",
  });
  console.info(`%c SHOP-PARCELS-CARD %c ${CARD_VERSION} `, "background:#5a31f4;color:#fff", "");
}
