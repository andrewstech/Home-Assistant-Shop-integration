# Publishing to HACS

## 1. Put it on GitHub

1. Create an empty **public** repository named `shop` on GitHub (no README/licence,
   this repo already has them).
2. Push:
   ```powershell
   git remote add origin https://github.com/andrewstech/Home-Assistant-Shop-integration.git
   git push -u origin main
   ```
3. On the repo page → ⚙ next to **About**: add a description (e.g. *"Track your Shop
   (shop.com) parcels in Home Assistant, unofficial"*) and topics
   `home-assistant`, `hacs`, `homeassistant-integration`, `parcel-tracking`.
4. Make sure **Issues** are enabled (Settings → General → Features).
5. Check **Actions → Validate**: both *HACS* and *Hassfest* must pass.

At this point anyone can install it as a HACS **custom repository**.

## 2. Make a release

HACS installs from releases when they exist.

1. Bump `version` in `custom_components/shop_app/manifest.json` (and `CARD_VERSION`
   in `const.py` and `www/shop-parcels-card.js` if the card changed).
2. Commit, then GitHub → **Releases → Draft a new release**, tag `v0.3.0`
   (matching the manifest), and publish.

## 3. Icon: home-assistant/brands

Home Assistant and HACS show integration icons from the
[home-assistant/brands](https://github.com/home-assistant/brands) repository.
HACS also requires a brands entry before it accepts an integration into the default list.

1. Fork `home-assistant/brands`.
2. Add `custom_integrations/shop_app/icon.png` and `icon@2x.png` from this repo's
   `brand/` folder (256×256 and 512×512, transparent background).
3. Open a pull request.

The icons are also in `custom_components/shop_app/brand/`, for Home Assistant
versions that read brand images from the integration folder.

## 4. HACS default list (optional)

Once the release, brands entry and passing workflow are in place, open a pull request
to [hacs/default](https://github.com/hacs/default) adding `andrewstech/Home-Assistant-Shop-integration` to the
`integration` file, following the checklist in that repo's PR template.
Until then, people can still add it as a custom repository (step 1).
