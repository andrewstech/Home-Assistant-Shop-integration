<p align="center"><img src="brand/icon.png" width="128" alt=""></p>

# Shop for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Validate](https://github.com/andrewstech/Home-Assistant-Shop-integration/actions/workflows/validate.yml/badge.svg)](https://github.com/andrewstech/Home-Assistant-Shop-integration/actions/workflows/validate.yml)

Unofficial custom integration that brings your parcels and orders from
[Shop](https://shop.com) (Shopify's consumer shopping app) into Home Assistant:
counts, tracking numbers and history, map pins, and a dashboard card. It talks to
the same private web API the shop.com website uses. See
[docs/SHOP_API.md](docs/SHOP_API.md) for the endpoints.

> **Unofficial and fragile.** Not affiliated with or endorsed by Shopify. The API is
> undocumented and can change at any time; using it this way is probably outside
> Shop's terms of service. Keep the update interval modest (default 30 min).

## Install

### HACS (recommended)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=andrewstech&repository=Home-Assistant-Shop-integration)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/andrewstech/Home-Assistant-Shop-integration`,
   type **Integration**.
2. Search HACS for **Shop**, download it, and restart Home Assistant.
3. **Settings → Devices & services → Add integration → Shop**.

### Manual

Copy `custom_components/shop_app` into your Home Assistant `config/custom_components/`
folder, restart Home Assistant, then add the integration as above.

## Getting the cookie

Shop's login has an hCaptcha check, so Home Assistant can't log in by itself.
You sign in in a browser and give Home Assistant that browser session:

1. In Chrome/Edge/Firefox, sign in at <https://shop.com/orders>.
2. Press **F12**, open the **Network** tab, then reload the page.
3. Click the request named **`orders`** (filter by `orders` if needed).
4. Under **Request Headers**, find **`cookie`**, right-click its value and copy it.
5. Paste it into the integration's **Cookie header** field.

If Shop rejects the cookie, also paste that request's `user-agent` header in the
optional field: some sessions are tied to the browser that created them.

Home Assistant saves the cookies Shop renews on each update. When the session
finally expires you'll get a **re-authenticate** prompt: repeat the steps above.

The cookie is a login to your Shop account. Treat it like a password.

## Entities

| Entity | State | Attributes |
|---|---|---|
| Active parcels | parcels/orders still on their way | `parcels`: name, seller, carrier, status, step, progress, eta, tracking_code, tracking_url, events, latitude/longitude, url; plus `last_update`, `update_interval_minutes` |
| Out for delivery | parcels at the *out for delivery* step | `parcels` |
| Delivered today | parcels delivered today (local time) | `parcels` |
| Delivery problems | active parcels with a carrier exception | `parcels` |
| Last delivered | timestamp of the most recent delivery | that parcel's details |
| Recent parcels | parcels on the first pages of your Shop history | `parcels` |
| Incoming parcels | not yet delivered, in the [parcel contract](https://ha-parcel-integrations.github.io/contract/) shape | `parcels` |
| Delivered parcels | deliveries from the last 7 days, in that same shape | `parcels` |
| Awaiting pickup | incoming parcels ready to collect | `parcels` |
| En route to pickup point | incoming parcels headed to a pickup point | `parcels` |
| Refresh (button) | fetch from Shop now | |
| `geo_location.*` | one map pin per parcel with a known position | carrier, status, eta, tracking_code |

Tracking numbers and history (last 15 events) are fetched for up to 10 active
parcels. Parcel lists are kept out of the recorder so they don't bloat history.

The four contract sensors are for [Parcel Aggregator](https://github.com/ha-parcel-integrations/ha-parcel-aggregator).
The Shop parcels card does not use them. It still reads Active parcels and
Recent parcels, with the same attributes as before. Delivered parcels keeps
the last 7 days. Tracking numbers for those courier deliveries are fetched in
addition to the 10 active parcels, and that fetch does not change the card's
attributes.

### Map pins

Each active parcel for which Shop reports a position (a live carrier location, a
pickup point, or a tracking event with coordinates) becomes a `geo_location`
entity with source `shop_app`. Pins show on any map card with
`geo_location_sources: [shop_app]` and disappear when the parcel arrives. Not every
carrier gives Shop coordinates, so some parcels never get a pin.

## Shop parcels card

The integration ships its own dashboard card and loads it automatically. There's no
resource to add. Edit a dashboard → **Add card** → **Shop parcels**, or in YAML:

```yaml
type: custom:shop-parcels-card
entity: sensor.shop_you_example_com_active_parcels
# recent_entity: sensor.shop_you_example_com_recent_parcels  # guessed if omitted
title: Parcels
show_map: true       # Home Assistant's map with the parcel pins and your home
show_recent: true    # "Recent" tab
show_refresh: true   # refresh icon in the header
max_recent: 10
```

Each parcel shows its image or carrier, a status badge, a 5-step progress bar, the
ETA and latest event. **Tracking details** opens the tracking number (tap to copy),
links to the carrier and to Shop, a map-pin button, and the full event timeline. The
header shows "Updated N min ago · checks every N min" and a refresh button.

After updating, hard-refresh the browser (Ctrl+F5) if the card looks out of date.

## Options

**Settings → Devices & services → Shop → Configure → Check every**: 10–1440
minutes (default 30). The integration reloads with the new interval when you save.

## Refreshing now

- The **Refresh** button entity on the Shop device.
- The **`shop_app.refresh`** action (optional `config_entry_id` for one account).
- The refresh icon in the Shop parcels card header.

Requests less than 30 s apart are merged into one, so a stuck button or a looping
automation can't hammer Shop.

## License

The code is MIT licensed. "Shop", "Shopify" and the Shop logo used as this
integration's icon are trademarks of Shopify Inc., used only to identify the service
this integration connects to. This project is not affiliated with or endorsed by
Shopify, and the MIT licence does not cover the logo.
