"""Client for the (undocumented) shop.com web API.

Kept free of Home Assistant imports so it can be exercised on its own.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import (
    BASE_URL,
    DEFAULT_USER_AGENT,
    DELIVERY_DATA_URL,
    MAX_ACTIVE_PAGES,
    MAX_DETAIL_FETCHES,
    MAX_EVENTS,
    ORDERS_URL,
    RECENT_PAGES,
    USER_URL,
)
from .contract import extract_eta_window, tracking_fetch_candidates

_LOGGER = logging.getLogger(__name__)
_BASE = URL(BASE_URL + "/")
_TIMEOUT = aiohttp.ClientTimeout(total=30)


class ShopError(Exception):
    """Base error."""


class ShopAuthError(ShopError):
    """The session cookie is missing, expired or rejected."""


class ShopApiError(ShopError):
    """Unexpected response from shop.com."""


# ---------------------------------------------------------------------------
# Cookies
# ---------------------------------------------------------------------------


def parse_cookie_header(raw: str) -> dict[str, str]:
    """Parse a pasted `Cookie:` header value (also tolerates the `cookie:` prefix)."""
    raw = raw.strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[len("cookie:") :].strip()
    cookies: dict[str, str] = {}
    for part in raw.replace("\n", ";").split(";"):
        if "=" not in part:
            continue
        name, _, value = part.strip().partition("=")
        name = name.strip()
        if name:
            cookies[name] = value.strip()
    return cookies


# ---------------------------------------------------------------------------
# Remix "turbo-stream" decoding (used by the *.data route loaders)
# ---------------------------------------------------------------------------

_HOLE, _NAN, _NEG_INF, _NEG_ZERO, _NULL, _POS_INF, _UNDEFINED = (
    -1,
    -2,
    -3,
    -4,
    -5,
    -6,
    -7,
)
_SENTINELS: dict[int, Any] = {
    _HOLE: None,
    _NAN: float("nan"),
    _NEG_INF: float("-inf"),
    _NEG_ZERO: -0.0,
    _NULL: None,
    _POS_INF: float("inf"),
    _UNDEFINED: None,
}


def decode_turbo_stream(text: str) -> Any:
    """Decode the first chunk of a turbo-stream payload into plain Python data.

    The payload is a flat JSON array; objects are ``{"_<keyIdx>": <valueIdx>}``
    and arrays are lists of indices. Deferred chunks (``P<n>:[...]`` lines) are
    ignored: promises decode to ``None``.
    """
    first_line = text.split("\n", 1)[0]
    values: list[Any] = json.loads(first_line)
    cache: dict[int, Any] = {}

    def hydrate(idx: int) -> Any:
        if idx < 0:
            return _SENTINELS.get(idx)
        if idx in cache:
            return cache[idx]
        raw = values[idx]
        if isinstance(raw, dict):
            obj: dict[str, Any] = {}
            cache[idx] = obj
            for key, val_idx in raw.items():
                key_name = values[int(key[1:])] if key.startswith("_") else key
                obj[str(key_name)] = hydrate(val_idx)
            return obj
        if isinstance(raw, list):
            if raw and isinstance(raw[0], str):
                tag = raw[0]
                if tag == "D":  # Date (ms since epoch)
                    result: Any = datetime.fromtimestamp(raw[1] / 1000).isoformat()
                elif tag in ("P", "Z", "Y", "R", "E", "W"):  # promise/symbol/etc.
                    result = None
                elif tag in ("S", "M"):  # Set / Map
                    result = [hydrate(i) for i in raw[1:]]
                else:
                    result = None
                cache[idx] = result
                return result
            arr: list[Any] = []
            cache[idx] = arr
            arr.extend(hydrate(i) for i in raw)
            return arr
        cache[idx] = raw
        return raw

    return hydrate(0)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class Parcel:
    """A tracked delivery (or an order not yet shipped)."""

    id: str
    kind: str  # "delivery" or "order"
    name: str
    seller: str | None
    carrier: str | None
    carrier_id: str | None
    status: str | None  # e.g. DELIVERED, IN_TRANSIT, READY_FOR_PICK_UP
    state: str | None  # ACTIVE / PAST
    step: str | None  # PREPARING, LABEL_CREATED, IN_TRANSIT, OUT_FOR_DELIVERY, COMPLETE
    step_name: str | None
    progress: float | None
    eta: str | None
    delivered_at: str | None
    exceptions: list[str] = field(default_factory=list)
    order_id: str | None = None
    tracking_code: str | None = None
    tracking_url: str | None = None
    last_event: str | None = None
    last_event_time: str | None = None
    last_event_location: str | None = None
    carrier_logo: str | None = None
    image: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)  # newest first
    latitude: float | None = None
    longitude: float | None = None
    location_name: str | None = None
    # Contract-only. Kept off as_dict() so the parcels card payload stays put.
    item_titles: list[str] = field(default_factory=list)
    pickup_point: str | None = None
    eta_from: str | None = None
    eta_to: str | None = None
    contract_tracking_code: str | None = None
    delivery_flags: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        if self.kind == "order" and self.order_id:
            return f"{BASE_URL}/orders/{self.order_id}"
        return f"{BASE_URL}/deliveries/{quote(self.id, safe='')}"

    @property
    def delivered_at_dt(self) -> datetime | None:
        if not self.delivered_at:
            return None
        try:
            return datetime.fromisoformat(self.delivered_at.replace("Z", "+00:00"))
        except ValueError:
            return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "name": self.name,
            "seller": self.seller,
            "carrier": self.carrier,
            "status": self.status,
            "step": self.step,
            "step_name": self.step_name,
            "progress": self.progress,
            "eta": self.eta,
            "delivered_at": self.delivered_at,
            "exceptions": self.exceptions,
            "tracking_code": self.tracking_code,
            "tracking_url": self.tracking_url,
            "last_event": self.last_event,
            "last_event_time": self.last_event_time,
            "last_event_location": self.last_event_location,
            "carrier_logo": self.carrier_logo,
            "image": self.image,
            "events": self.events,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "location_name": self.location_name,
            "url": self.url,
        }


@dataclass
class ShopData:
    """Everything one refresh produced."""

    active: list[Parcel]
    recent: list[Parcel]


def _get(d: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


_COORD_KEYS = ("coordinate", "coordinates", "mapCoordinate", "location", "position")


def _as_latlon(value: Any) -> tuple[float, float] | None:
    """Accept [lat, lon], {latitude, longitude} or {lat, lng}."""
    try:
        if isinstance(value, (list, tuple)) and len(value) == 2:
            lat, lon = float(value[0]), float(value[1])
        elif isinstance(value, dict):
            lat = value.get("latitude", value.get("lat"))
            lon = value.get("longitude", value.get("lng", value.get("lon")))
            if lat is None or lon is None:
                return None
            lat, lon = float(lat), float(lon)
        else:
            return None
    except (TypeError, ValueError):
        return None
    if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0.0, 0.0):
        return lat, lon
    return None


def find_coordinate(obj: Any, depth: int = 4) -> tuple[float, float] | None:
    """Find the first plausible coordinate in a nested Shop object."""
    if depth < 0 or obj is None:
        return None
    direct = _as_latlon(obj) if isinstance(obj, dict) else None
    if direct:
        return direct
    if isinstance(obj, dict):
        for key in _COORD_KEYS:
            if key in obj:
                found = _as_latlon(obj[key]) or find_coordinate(obj[key], depth - 1)
                if found:
                    return found
        for key, val in obj.items():
            if key not in _COORD_KEYS and isinstance(val, dict):
                found = find_coordinate(val, depth - 1)
                if found:
                    return found
    return None


def _location_name(obj: Any) -> str | None:
    if not isinstance(obj, dict):
        return None
    for key in ("description", "name", "formattedAddress", "address", "city"):
        val = obj.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def _apply_location(parcel: Parcel, *sources: Any) -> None:
    """Set the parcel's map position from the first source that has one."""
    for src in sources:
        coord = find_coordinate(src)
        if coord:
            parcel.latitude, parcel.longitude = coord
            parcel.location_name = _location_name(src) or _location_name(
                _get(src, "location")
            )
            return


_TITLE_KEYS = ("title", "name", "productTitle", "displayName")


def _string_field(obj: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _item_titles(node: Any) -> list[str]:
    """Item titles when the payload has them. The list route usually does not."""
    if not isinstance(node, dict):
        return []
    items = _get(node, "lineItems", "nodes")
    if items is None and isinstance(node.get("lineItems"), list):
        items = node["lineItems"]
    if not isinstance(items, list):
        return []
    titles: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _string_field(item, _TITLE_KEYS)
        if title is None and isinstance(item.get("product"), dict):
            title = _string_field(item["product"], _TITLE_KEYS)
        if title:
            titles.append(title)
    return titles


def _titles_from_detail(detail: dict[str, Any]) -> list[str]:
    titles = _item_titles(detail)
    if titles:
        return titles
    order = detail.get("order")
    if isinstance(order, dict):
        return _item_titles(order)
    return []


def _pickup_point_name(node: Any) -> str | None:
    if not isinstance(node, dict):
        return None
    for key in ("pickupLocation", "mapPickupLocation"):
        loc = node.get(key)
        if not isinstance(loc, dict):
            continue
        for field in ("name", "description", "formattedAddress"):
            value = loc.get(field)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())
    return None


def _flag_names(node: Any) -> list[str]:
    if not isinstance(node, dict):
        return []
    names: list[str] = []
    for flag in node.get("deliveryFlags") or []:
        if isinstance(flag, dict):
            flag = flag.get("kind") or flag.get("name") or flag.get("type")
        if isinstance(flag, str) and flag.strip():
            names.append(flag.strip())
    return names


def absorb_contract_detail(parcel: Parcel, detail: dict[str, Any]) -> None:
    """Copy contract fields off a delivery detail without touching card fields.

    Tracking number, events, and map position for the parcels card are applied
    by the active-parcel loop. This only fills fields ``as_dict`` does not emit.
    """
    tracker = detail.get("tracker") if isinstance(detail.get("tracker"), dict) else {}
    code = tracker.get("trackingCode") if isinstance(tracker, dict) else None
    if isinstance(code, str) and code.strip():
        parcel.contract_tracking_code = code.strip()
    start, end = extract_eta_window(detail)
    if start or end:
        parcel.eta_from, parcel.eta_to = start, end
    titles = _titles_from_detail(detail)
    if titles:
        parcel.item_titles = titles
    name = _pickup_point_name(detail)
    if name:
        parcel.pickup_point = name
    flags = _flag_names(detail)
    if flags:
        parcel.delivery_flags = flags


def _share_contract_fields(*groups: list[Parcel]) -> None:
    """Give every copy of a delivery the contract fields found on any copy."""
    by_id: dict[str, list[Parcel]] = {}
    for group in groups:
        for parcel in group:
            by_id.setdefault(parcel.id, []).append(parcel)
    for siblings in by_id.values():
        tracking = next(
            (
                p.contract_tracking_code
                for p in siblings
                if isinstance(p.contract_tracking_code, str) and p.contract_tracking_code.strip()
            ),
            None,
        )
        if tracking is None:
            tracking = next(
                (
                    p.tracking_code.strip()
                    for p in siblings
                    if isinstance(p.tracking_code, str) and p.tracking_code.strip()
                ),
                None,
            )
        eta = next(
            ((p.eta_from, p.eta_to) for p in siblings if p.eta_from or p.eta_to),
            (None, None),
        )
        titles = next((p.item_titles for p in siblings if p.item_titles), None)
        pickup = next((p.pickup_point for p in siblings if p.pickup_point), None)
        flags = next((p.delivery_flags for p in siblings if p.delivery_flags), None)
        for parcel in siblings:
            if tracking and not parcel.contract_tracking_code:
                parcel.contract_tracking_code = tracking
            if eta[0] and not parcel.eta_from:
                parcel.eta_from, parcel.eta_to = eta
            if titles and not parcel.item_titles:
                parcel.item_titles = list(titles)
            if pickup and not parcel.pickup_point:
                parcel.pickup_point = pickup
            if flags and not parcel.delivery_flags:
                parcel.delivery_flags = list(flags)


def _parcel_from_delivery(
    node: dict[str, Any],
    *,
    seller: str | None = None,
    order_id: str | None = None,
    image: str | None = None,
    item_titles: list[str] | None = None,
) -> Parcel:
    exceptions = [
        str(e.get("message") or e.get("kind") or e)
        if isinstance(e, dict)
        else str(e)
        for e in (node.get("exceptions") or [])
    ]
    eta_from, eta_to = extract_eta_window(node)
    parcel = Parcel(
        id=str(node.get("id")),
        kind="delivery",
        name=node.get("customName") or node.get("name") or "Parcel",
        seller=node.get("sellerName") or seller,
        carrier=_get(node, "tracker", "carrierInfo", "name"),
        carrier_id=_get(node, "tracker", "carrierInfo", "id"),
        status=node.get("status"),
        state=node.get("state"),
        step=_get(node, "progress", "currentStep", "kind"),
        step_name=_get(node, "progress", "currentStep", "name"),
        progress=_get(node, "progress", "fillRatio"),
        eta=_get(node, "etaInfo", "formattedEtaDateAndTime"),
        delivered_at=node.get("deliveredAt"),
        exceptions=exceptions,
        order_id=order_id or _get(node, "order", "id"),
        carrier_logo=_get(node, "tracker", "carrierInfo", "imageUrl"),
        image=image,
        item_titles=_item_titles(node) or list(item_titles or []),
        pickup_point=_pickup_point_name(node),
        eta_from=eta_from,
        eta_to=eta_to,
        delivery_flags=_flag_names(node),
    )
    _apply_location(
        parcel,
        node.get("currentLocationDetails"),
        node.get("mapPickupLocation"),
        node.get("pickupLocation"),
    )
    return parcel


def _order_image(node: dict[str, Any]) -> str | None:
    items = _get(node, "lineItems", "nodes") or []
    for item in items:
        url = _get(item, "image", "url")
        if url:
            return url
    return _get(node, "shop", "visualTheme", "logoImage", "url")


def parcels_from_nodes(nodes: list[dict[str, Any]]) -> list[Parcel]:
    """Flatten the mixed Delivery/Order list into parcels."""
    parcels: list[Parcel] = []
    for node in nodes:
        typename = node.get("__typename")
        if typename == "Delivery":
            parcels.append(_parcel_from_delivery(node))
        elif typename == "Order":
            shop_name = _get(node, "shop", "name")
            order_id = str(node.get("id"))
            image = _order_image(node)
            titles = _item_titles(node)
            deliveries = _get(node, "deliveries", "nodes") or []
            for delivery in deliveries:
                parcels.append(
                    _parcel_from_delivery(
                        delivery,
                        seller=shop_name,
                        order_id=order_id,
                        image=image,
                        item_titles=titles,
                    )
                )
            if not deliveries:
                parcels.append(
                    Parcel(
                        id=order_id,
                        kind="order",
                        name=shop_name or "Order",
                        seller=shop_name,
                        carrier=None,
                        carrier_id=None,
                        status=(node.get("deliveryStatus") or "").upper() or None,
                        state="PAST" if node.get("displayAsPastOrder") else "ACTIVE",
                        step=None,
                        step_name=node.get("displayStatus"),
                        progress=None,
                        eta=None,
                        delivered_at=node.get("markedAsDeliveredAt"),
                        order_id=order_id,
                        image=image,
                        item_titles=titles,
                    )
                )
    return parcels


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class ShopClient:
    """Talks to shop.com with a browser session cookie."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        cookie_header: str,
        user_agent: str | None = None,
    ) -> None:
        """`session` must have its own CookieJar (it will hold Shop's cookies)."""
        self._session = session
        self._user_agent = user_agent or DEFAULT_USER_AGENT
        cookies = parse_cookie_header(cookie_header)
        if not cookies:
            raise ShopAuthError("No cookies found in the pasted value")
        session.cookie_jar.update_cookies(cookies, _BASE)

    def export_cookies(self) -> str:
        """Current shop.com cookies as a header value (Shop may rotate them)."""
        jar = self._session.cookie_jar.filter_cookies(_BASE)
        return "; ".join(f"{name}={morsel.value}" for name, morsel in jar.items())

    def _headers(self, referer: str) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": BASE_URL,
            "Referer": referer,
        }

    async def _request(
        self, method: str, url: str, *, referer: str, json_body: Any = None
    ) -> aiohttp.ClientResponse:
        try:
            resp = await self._session.request(
                method,
                url,
                headers=self._headers(referer),
                json=json_body,
                allow_redirects=False,
                timeout=_TIMEOUT,
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ShopApiError(f"Cannot reach shop.com: {err}") from err
        if resp.status in (401, 403) or 300 <= resp.status < 400:
            resp.release()
            raise ShopAuthError(f"shop.com rejected the session (HTTP {resp.status})")
        if resp.status >= 400:
            resp.release()
            raise ShopApiError(f"shop.com returned HTTP {resp.status} for {url}")
        return resp

    async def async_get_user(self) -> dict[str, Any]:
        """Return the signed-in user (`id`, `email`, `displayName`, …)."""
        resp = await self._request("GET", USER_URL, referer=f"{BASE_URL}/account")
        try:
            data = await resp.json(content_type=None)
        except (ValueError, aiohttp.ContentTypeError) as err:
            raise ShopApiError("User endpoint did not return JSON") from err
        user = data.get("currentUser") if isinstance(data, dict) else None
        if not user:
            raise ShopAuthError("Not signed in")
        return user

    async def _orders_page(self, status: str, after: str | None) -> dict[str, Any]:
        body: dict[str, str] = {"status": status}
        if after:
            body["after"] = after
        resp = await self._request(
            "POST", ORDERS_URL, referer=f"{BASE_URL}/orders", json_body=body
        )
        try:
            data = await resp.json(content_type=None)
        except (ValueError, aiohttp.ContentTypeError) as err:
            raise ShopApiError("Orders endpoint did not return JSON") from err
        if not isinstance(data, dict):
            raise ShopApiError("Unexpected orders response")
        if data.get("error") == "UNAUTHORIZED":
            raise ShopAuthError("Session expired")
        if data.get("error"):
            raise ShopApiError(f"Orders endpoint error: {data['error']}")
        return data.get("deliveriesOrdersList") or {}

    async def async_list(self, status: str, max_pages: int) -> list[Parcel]:
        """Read up to `max_pages` pages of the orders list."""
        nodes: list[dict[str, Any]] = []
        after: str | None = None
        for _ in range(max_pages):
            page = await self._orders_page(status, after)
            nodes.extend(page.get("nodes") or [])
            info = page.get("pageInfo") or {}
            if not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        return parcels_from_nodes(nodes)

    async def async_delivery_detail(self, delivery_id: str) -> dict[str, Any] | None:
        """Fetch tracking number and events for one delivery (best effort)."""
        url = DELIVERY_DATA_URL.format(delivery_id=quote(delivery_id, safe=""))
        resp = await self._request("GET", url, referer=f"{BASE_URL}/orders")
        text = await resp.text()
        try:
            decoded = decode_turbo_stream(text)
        except (ValueError, IndexError, TypeError, KeyError) as err:
            _LOGGER.debug("Could not decode delivery %s: %s", delivery_id, err)
            return None
        if not isinstance(decoded, dict):
            return None
        for route in decoded.values():
            delivery = _get(route, "data", "delivery")
            if isinstance(delivery, dict):
                return delivery
        return None

    async def async_fetch(self) -> ShopData:
        """One full refresh: active parcels (with tracking detail) + recent ones."""
        active = [
            p
            for p in await self.async_list("active", MAX_ACTIVE_PAGES)
            if p.state != "PAST"
        ]
        recent = await self.async_list("all", RECENT_PAGES)

        for parcel in [p for p in active if p.kind == "delivery"][:MAX_DETAIL_FETCHES]:
            try:
                detail = await self.async_delivery_detail(parcel.id)
            except ShopAuthError:
                raise
            except ShopError as err:
                _LOGGER.debug("Detail for %s failed: %s", parcel.id, err)
                continue
            if not detail:
                continue
            tracker = detail.get("tracker") or {}
            parcel.tracking_code = tracker.get("trackingCode")
            parcel.tracking_url = tracker.get("trackingUrl")
            events = [e for e in (_get(detail, "events", "nodes") or []) if isinstance(e, dict)]
            parcel.events = [_event_dict(e) for e in events[:MAX_EVENTS]]  # newest first
            if events:
                latest = events[0]
                parcel.last_event = latest.get("message")
                parcel.last_event_time = latest.get("formattedHappenedAt")
                parcel.last_event_location = _get(latest, "location", "description")
            if parcel.latitude is None:
                # Live location first, then the newest event that has a position.
                _apply_location(
                    parcel,
                    detail.get("currentLocationDetails"),
                    *[e.get("location") for e in events],
                    detail.get("mapPickupLocation"),
                    detail.get("pickupLocation"),
                )
            absorb_contract_detail(parcel, detail)

        # Delivered history is not in the active detail cap. Fetch tracking for
        # courier deliveries inside the contract retention window only, and do
        # not write card fields (tracking_code, events, coordinates) on them.
        _share_contract_fields(active, recent)
        now = datetime.now(timezone.utc)
        for parcel in tracking_fetch_candidates(active, recent, now=now):
            try:
                detail = await self.async_delivery_detail(parcel.id)
            except ShopAuthError:
                raise
            except ShopError as err:
                _LOGGER.debug("Detail for %s failed: %s", parcel.id, err)
                continue
            if detail:
                absorb_contract_detail(parcel, detail)
        _share_contract_fields(active, recent)

        return ShopData(active=active, recent=recent)


def _event_dict(event: dict[str, Any]) -> dict[str, Any]:
    coord = find_coordinate(event.get("location"))
    return {
        "time": event.get("formattedHappenedAt"),
        "message": event.get("message"),
        "status": event.get("status"),
        "location": _get(event, "location", "description"),
        "latitude": coord[0] if coord else None,
        "longitude": coord[1] if coord else None,
    }
