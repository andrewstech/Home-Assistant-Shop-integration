"""Parcel Aggregator contract: status, shape, and the four source buckets.

Pure functions. The parcels card keeps Shop's own sensor payload; only the
contract sensors use this module. No events are emitted here.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any

from .const import (
    CONTENTS_MAX_LEN,
    DELIVERED_RETENTION_DAYS,
    SHOP_CARRIER,
    STEP_COMPLETE,
    STEP_IN_TRANSIT,
    STEP_LABEL_CREATED,
    STEP_OUT_FOR_DELIVERY,
    STEP_PREPARING,
    STEP_READY_FOR_PICKUP,
)

_LOGGER = logging.getLogger(__name__)

# Keys on every contract parcel, in contract order. `raw` is omitted: the
# aggregator drops it, and the card sensors already carry Shop's own record.
CONTRACT_KEYS = (
    "carrier",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "status",
    "raw_status",
    "delivered",
    "delivered_at",
    "planned_from",
    "planned_to",
    "pickup",
    "pickup_point",
    "url",
    "weight",
    "dimensions",
    "history",
)

CONTRACT_BUCKET_KEYS = (
    "incoming_parcels",
    "delivered_parcels",
    "awaiting_pickup",
    "en_route_to_pickup_point",
)

# Shop status (or, where noted, step) → contract status.
_STATUS_MAP = {
    "PREPARING": "registered",
    "LABEL_CREATED": "registered",
    "IN_TRANSIT": "in_transit",
    "OUT_FOR_DELIVERY": "out_for_delivery",
    "READY_FOR_PICK_UP": "at_pickup_point",
    "DELIVERED": "delivered",
    "DELIVERY_NOT_COMPLETED": "problem",
}
_STEP_MAP = {
    STEP_PREPARING: "registered",
    STEP_LABEL_CREATED: "registered",
    STEP_IN_TRANSIT: "in_transit",
    STEP_OUT_FOR_DELIVERY: "out_for_delivery",
    STEP_READY_FOR_PICKUP: "at_pickup_point",
}

_NO_WINDOW = frozenset({"at_pickup_point", "returning", "delivered"})
_CONTENTS_FILLER = frozenset({"parcel"})
_PICKUP_FLAGS = frozenset(
    {
        "PICKUP",
        "LOCAL_PICKUP",
        "IN_STORE_PICKUP",
        "STORE_PICKUP",
        "READY_FOR_PICKUP",
        "READY_FOR_PICK_UP",
    }
)
_ETA_PAIRS = (
    ("start", "end"),
    ("startsAt", "endsAt"),
    ("from", "to"),
    ("min", "max"),
    ("minDate", "maxDate"),
    ("earliest", "latest"),
    ("plannedFrom", "plannedTo"),
    ("windowStart", "windowEnd"),
    ("etaStart", "etaEnd"),
)
_ETA_SINGLES = (
    "eta",
    "estimatedDeliveryAt",
    "promisedDeliveryAt",
    "expectedDeliveryAt",
    "deliveryAt",
    "at",
    "date",
)
_ETA_NESTED = ("window", "dateRange", "range", "etaWindow", "deliveryWindow")

_unmapped_logged: set[str] = set()


def parse_iso(value: object) -> datetime | None:
    """Parse an ISO datetime. Display phrases and anything else return None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) < 10 or text[4] != "-" or text[7] != "-":
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def extract_eta_window(node: Any) -> tuple[str | None, str | None]:
    """Return ISO window strings from a delivery payload, never a display ETA.

    `formattedEtaDateAndTime` is ignored. Until a real timestamp shows up on
    the detail (or the list node), both ends stay None.
    """
    if not isinstance(node, dict):
        return None, None
    containers: list[dict[str, Any]] = []
    eta = node.get("etaInfo")
    if isinstance(eta, dict):
        containers.append(eta)
    for key in ("deliveryWindow", "etaWindow", "estimatedDeliveryWindow"):
        value = node.get(key)
        if isinstance(value, dict):
            containers.append(value)
    for container in containers:
        found = _window_from_mapping(container)
        if found != (None, None):
            return found
    return None, None


def _window_from_mapping(eta: dict[str, Any]) -> tuple[str | None, str | None]:
    for start_key, end_key in _ETA_PAIRS:
        start = _iso_text(eta.get(start_key))
        end = _iso_text(eta.get(end_key))
        if start or end:
            return start, end
    for key in _ETA_NESTED:
        nested = eta.get(key)
        if isinstance(nested, dict):
            found = _window_from_mapping(nested)
            if found != (None, None):
                return found
    for key in _ETA_SINGLES:
        if "formatted" in key.lower():
            continue
        text = _iso_text(eta.get(key))
        if text:
            return text, None
    return None, None


def _iso_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if parse_iso(text) is None:
        return None
    return text


def resolve_status(
    status: str | None, step: str | None, exceptions: list[Any] | None
) -> str | None:
    """Map Shop status and step onto a contract status.

    ``None`` means the row is not a parcel (`PURCHASED_IN_STORE`).
    A non-empty exceptions list is `problem`, except when Shop already says
    the parcel was delivered. `READY_FOR_PICKUP` is a step kind; the status
    string is `READY_FOR_PICK_UP`.
    """
    status_u = (status or "").strip().upper()
    step_u = (step or "").strip().upper()
    if status_u == "PURCHASED_IN_STORE":
        return None
    # COMPLETE is the last progress step (the card labels it Delivered).
    # An explicit status other than delivered still wins.
    if status_u == "DELIVERED" or (
        step_u == STEP_COMPLETE and status_u in ("", "DELIVERED", "COMPLETE")
    ):
        return "delivered"
    if status_u == "DELIVERY_NOT_COMPLETED" or _has_exceptions(exceptions):
        return "problem"
    if status_u == "READY_FOR_PICK_UP" or step_u == STEP_READY_FOR_PICKUP:
        return "at_pickup_point"
    mapped = _STATUS_MAP.get(status_u) or _STEP_MAP.get(step_u)
    if mapped:
        return mapped
    _warn_unmapped(status, step)
    return "unknown"


def _has_exceptions(exceptions: list[Any] | None) -> bool:
    if not exceptions:
        return False
    return any(str(item).strip() for item in exceptions)


def _warn_unmapped(status: str | None, step: str | None) -> None:
    key = f"{status}|{step}"
    if key in _unmapped_logged:
        return
    _unmapped_logged.add(key)
    _LOGGER.warning(
        "Unmapped Shop parcel status %r step %r; reporting status 'unknown'",
        status,
        step,
    )


def join_contents(values: list[Any] | None) -> str | None:
    """Collapse item titles to one string of at most 120 characters, or None.

    Several titles join as ``"A; B"``. ``"Parcel"`` and blanks become None,
    never ``""``.
    """
    seen: list[str] = []
    for value in values or []:
        cleaned = _clean_contents(value)
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    if not seen:
        return None
    return _clean_contents("; ".join(seen))


def _clean_contents(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text or text.casefold() in _CONTENTS_FILLER:
        return None
    text = text[:CONTENTS_MAX_LEN].rstrip()
    return text or None


def planned_window(
    start: str | None, end: str | None
) -> tuple[str | None, str | None]:
    """Return a real ISO window. A single timestamp runs until 23:59:59."""
    first_text = start.strip() if isinstance(start, str) else None
    second_text = end.strip() if isinstance(end, str) else None
    first = parse_iso(first_text)
    second = parse_iso(second_text)
    if first is None and second is None:
        return None, None
    if first is not None and second is not None:
        if second < first:
            first_text, second_text = second_text, first_text
        return first_text, second_text
    only = first if first is not None else second
    only_text = first_text if first is not None else second_text
    if only is None or not only_text:
        return None, None
    return _single_window(only, only_text)


def _single_window(moment: datetime, original: str | None) -> tuple[str, str | None]:
    text = (original or "").strip()
    zone = moment.tzinfo or timezone.utc
    local = moment.astimezone(zone)
    end = datetime.combine(local.date(), time(23, 59, 59), tzinfo=zone)
    if len(text) == 10:
        start = datetime.combine(local.date(), time.min, tzinfo=zone)
        return start.isoformat(), end.isoformat()
    if end <= moment:
        return text, None
    return text, end.isoformat()


def _courier(parcel: Any) -> str | None:
    value = getattr(parcel, "carrier", None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _tracking(parcel: Any) -> str | None:
    for value in (
        getattr(parcel, "tracking_code", None),
        getattr(parcel, "contract_tracking_code", None),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _shop_barcode(parcel: Any) -> str | None:
    value = getattr(parcel, "id", None)
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "None":
        return None
    return text


def _pickup_flag(parcel: Any) -> bool:
    flags = getattr(parcel, "delivery_flags", None) or []
    for flag in flags:
        if isinstance(flag, dict):
            flag = flag.get("kind") or flag.get("name") or flag.get("type")
        if not isinstance(flag, str):
            continue
        token = flag.strip().upper().replace("-", "_").replace(" ", "_")
        if token in _PICKUP_FLAGS:
            return True
    return False


def _raw_status(parcel: Any) -> str | None:
    status = getattr(parcel, "status", None)
    if isinstance(status, str) and status.strip():
        return status.strip()
    step = getattr(parcel, "step", None)
    if isinstance(step, str) and step.strip():
        return step.strip()
    return None


def _sender(parcel: Any) -> str | None:
    seller = getattr(parcel, "seller", None)
    if isinstance(seller, str) and seller.strip():
        return seller.strip()
    return None


def parcel_to_contract(parcel: Any) -> dict[str, Any] | None:
    """Return one contract parcel, or None when the row must not be emitted.

    Courier plus tracking number: barcode is the tracking number and carrier
    is the courier name. No courier: barcode is the Shop delivery id and
    carrier is ``Shop``. Courier without a tracking number: omit. Never emit
    a null barcode.
    """
    status = resolve_status(
        getattr(parcel, "status", None),
        getattr(parcel, "step", None),
        getattr(parcel, "exceptions", None),
    )
    if status is None:
        return None
    courier = _courier(parcel)
    tracking = _tracking(parcel)
    if courier and tracking:
        carrier, barcode = courier, tracking
    elif courier:
        return None
    else:
        barcode = _shop_barcode(parcel)
        if barcode is None:
            return None
        carrier = SHOP_CARRIER
    delivered = status == "delivered"
    if status in _NO_WINDOW:
        planned_from, planned_to = None, None
    else:
        planned_from, planned_to = planned_window(
            getattr(parcel, "eta_from", None),
            getattr(parcel, "eta_to", None),
        )
    pickup_point = getattr(parcel, "pickup_point", None)
    if not isinstance(pickup_point, str) or not pickup_point.strip():
        pickup_point = None
    else:
        pickup_point = " ".join(pickup_point.split())
    pickup = status == "at_pickup_point" or pickup_point is not None or _pickup_flag(parcel)
    delivered_at = None
    if delivered:
        raw_when = getattr(parcel, "delivered_at", None)
        if isinstance(raw_when, str) and parse_iso(raw_when) is not None:
            delivered_at = raw_when.strip()
    url = getattr(parcel, "url", None)
    if not isinstance(url, str) or not url.strip():
        url = None
    return {
        "carrier": carrier,
        "barcode": barcode,
        "sender": _sender(parcel),
        "receiver": None,
        "contents": join_contents(getattr(parcel, "item_titles", None)),
        "status": status,
        "raw_status": _raw_status(parcel),
        "delivered": delivered,
        "delivered_at": delivered_at,
        "planned_from": planned_from,
        "planned_to": planned_to,
        "pickup": pickup,
        "pickup_point": pickup_point,
        "url": url,
        "weight": None,
        "dimensions": None,
        "history": None,
    }


def within_delivered_retention(
    delivered_at: str | None, *, now: datetime
) -> bool:
    """Keep a delivered parcel from the last ``DELIVERED_RETENTION_DAYS``.

    A missing or unparseable timestamp is kept. The recent list is already
    only the first pages, and dropping it would hide a delivery we cannot date.
    """
    parsed = parse_iso(delivered_at)
    if parsed is None:
        return True
    cutoff = now - timedelta(days=DELIVERED_RETENTION_DAYS)
    return parsed >= cutoff


def needs_tracking_fetch(parcel: Any, *, now: datetime) -> bool:
    """True when a delivered courier parcel still has no tracking number.

    Limited to the delivered retention window. Carrier-less parcels do not
    need a detail call: their barcode is the Shop delivery id.
    """
    if getattr(parcel, "kind", None) != "delivery":
        return False
    if _courier(parcel) is None or _tracking(parcel):
        return False
    status = resolve_status(
        getattr(parcel, "status", None),
        getattr(parcel, "step", None),
        getattr(parcel, "exceptions", None),
    )
    if status != "delivered":
        return False
    raw_when = getattr(parcel, "delivered_at", None)
    return within_delivered_retention(
        raw_when if isinstance(raw_when, str) else None, now=now
    )


def tracking_fetch_candidates(
    active: list[Any], recent: list[Any], *, now: datetime
) -> list[Any]:
    """One object per id that still needs a tracking-number fetch."""
    seen: set[Any] = set()
    out: list[Any] = []
    for parcel in list(recent) + list(active):
        pid = getattr(parcel, "id", None)
        if pid in seen or not needs_tracking_fetch(parcel, now=now):
            continue
        seen.add(pid)
        out.append(parcel)
    return out


def contract_buckets(
    active: list[Any], recent: list[Any], *, now: datetime | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Build the four contract sensor lists. Incoming includes both pickup lists."""
    moment = now or datetime.now(timezone.utc)
    incoming = _convert(_dedupe_by_id(active), delivered=False)
    incoming = _dedupe_barcode(_sort_incoming(incoming))
    delivered_rows = _convert(_dedupe_by_id([*recent, *active]), delivered=True)
    delivered_rows = [
        row
        for row in delivered_rows
        if within_delivered_retention(row.get("delivered_at"), now=moment)
    ]
    delivered_rows = _dedupe_barcode(_sort_delivered(delivered_rows))
    awaiting = [row for row in incoming if row["status"] == "at_pickup_point"]
    en_route = [
        row
        for row in incoming
        if row["pickup"] and row["status"] not in ("at_pickup_point", "returning")
    ]
    return {
        "incoming_parcels": incoming,
        "delivered_parcels": delivered_rows,
        "awaiting_pickup": awaiting,
        "en_route_to_pickup_point": en_route,
    }


def _convert(parcels: list[Any], *, delivered: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for parcel in parcels:
        row = parcel_to_contract(parcel)
        if row is None:
            continue
        if delivered and not row["delivered"]:
            continue
        if not delivered and row["delivered"]:
            continue
        out.append(row)
    return out


def _dedupe_by_id(parcels: list[Any]) -> list[Any]:
    chosen: dict[Any, Any] = {}
    order: list[Any] = []
    for parcel in parcels:
        pid = getattr(parcel, "id", None)
        if pid not in chosen:
            chosen[pid] = parcel
            order.append(pid)
            continue
        current = chosen[pid]
        if _tracking(parcel) and not _tracking(current):
            chosen[pid] = parcel
    return [chosen[pid] for pid in order]


def _dedupe_barcode(parcels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, Any]] = set()
    out: list[dict[str, Any]] = []
    for parcel in parcels:
        key = (str(parcel.get("carrier") or "").casefold(), parcel.get("barcode"))
        if key in seen or not parcel.get("barcode"):
            continue
        seen.add(key)
        out.append(parcel)
    return out


def _sort_incoming(parcels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(parcel: dict[str, Any]) -> tuple[bool, datetime]:
        parsed = parse_iso(parcel.get("planned_from"))
        if parsed is None:
            return True, datetime.max.replace(tzinfo=timezone.utc)
        return False, parsed

    return sorted(parcels, key=key)


def _sort_delivered(parcels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(parcel: dict[str, Any]) -> tuple[bool, float]:
        parsed = parse_iso(parcel.get("delivered_at"))
        if parsed is None:
            return True, 0.0
        return False, -parsed.timestamp()

    return sorted(parcels, key=key)
