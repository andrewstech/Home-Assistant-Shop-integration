"""Constants for the Shop integration."""

from __future__ import annotations

DOMAIN = "shop_app"

BASE_URL = "https://shop.com"
ORDERS_URL = f"{BASE_URL}/web/api/orders"
USER_URL = f"{BASE_URL}/web/api/user"
DELIVERY_DATA_URL = BASE_URL + "/deliveries/{delivery_id}.data"

CONF_COOKIE = "cookie"
CONF_USER_AGENT = "user_agent"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 30  # minutes
MIN_SCAN_INTERVAL = 10  # minutes
MAX_SCAN_INTERVAL = 1440  # minutes (once a day)
# Manual refreshes closer together than this are merged (seconds).
MANUAL_REFRESH_COOLDOWN = 30

SERVICE_REFRESH = "refresh"

# Shop sessions come from a real browser login, so present as a browser.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# How many pages of the "all" list to read for recent deliveries (5 + 10/page).
RECENT_PAGES = 2
# Upper bound on active-list pages, in case of a very busy account.
MAX_ACTIVE_PAGES = 5
# Detail (tracking number, events) is fetched for at most this many active parcels.
MAX_DETAIL_FETCHES = 10
# Tracking events kept per parcel (newest first).
MAX_EVENTS = 15

# The parcels card, served by the integration itself.
CARD_FILENAME = "shop-parcels-card.js"
CARD_URL_PATH = f"/{DOMAIN}_static/{CARD_FILENAME}"
CARD_VERSION = "0.3.0"

# Progress step kinds seen on shop.com.
STEP_PREPARING = "PREPARING"
STEP_LABEL_CREATED = "LABEL_CREATED"
STEP_IN_TRANSIT = "IN_TRANSIT"
STEP_OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
STEP_COMPLETE = "COMPLETE"
# Live deliveries use this step kind. It is not one of the five progress steps.
STEP_READY_FOR_PICKUP = "READY_FOR_PICKUP"

# Carrier label when Shop has no courier. The aggregator dedupes on it.
SHOP_CARRIER = "Shop"
# How long a delivered parcel stays on the contract delivered sensor.
# Shop has no options flow; 7 days matches the parcel-suite default.
DELIVERED_RETENTION_DAYS = 7
CONTENTS_MAX_LEN = 120
