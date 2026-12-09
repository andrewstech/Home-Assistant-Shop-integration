# Shop (shop.com) private web API — findings

Observed 2026-12-09 from the shop.com website (shop.app redirects to shop.com).
Undocumented; may change without notice.

## Auth
- Session is held in **HttpOnly cookies** on `shop.com` (none readable from JS).
- No bearer token or CSRF header was needed for the endpoints below; same-origin
  cookies were enough. A request without a valid session returns `error: "UNAUTHORIZED"`
  (orders endpoint) or HTTP 401 (GraphQL).
- Login is OAuth 2 + PKCE against shop.app:
  `GET https://shop.app/oauth/authorize` with `client_id=1c146892-1789-4279-8a92-e2f34a28ca3e`
  (shop.com web client), `response_type=code`, `scope=email email:verified phone identities`,
  `redirect_uri=https://shop.com/web/auth/complete?lastpath=/orders`, S256 challenge, `state`.
  → redirects to `https://shop.app/accounts/login?...&next=OAuthContinue`
  → after login, back to `shop.com/web/auth/complete?code=…`, where shop.com's server
  exchanges the code and sets the session cookies (shop.com did not need our PKCE verifier).
- The login page drives `POST https://shop.app/accounts/authentication/graphql`
  (`x-csrf-token` header, `authenticationSessionId` + `encryptedState` carried step to step),
  e.g. `EmailInputNextStepMutation`. Without a captcha token it just returns
  `EMAIL_INPUT_STEP` again; the accepted call carries **`x-hcaptcha-token`** /
  `x-hcaptcha-site-key`. **The email step is hCaptcha-gated**, so the login cannot be
  automated from Home Assistant. A person has to log in in a real browser, and the
  integration takes the resulting shop.com session.

## `POST https://shop.com/web/api/orders`  ← main endpoint
Headers: `Content-Type: application/json`, `Accept: application/json`, session cookies.

Body (the site sends its URL search params as a JSON object):

| key      | values                                  |
|----------|-----------------------------------------|
| `status` | `all` (default), `active`, `past`, `archived` |
| `after`  | `pageInfo.endCursor` from previous page |
| `query`  | free-text search                        |

Response:
```json
{
  "error": null,                  // or "UNAUTHORIZED"
  "deliveriesOrdersList": {
    "nodes": [ Delivery | Order, ... ],   // 5 on first page, 10 per page after
    "pageInfo": { "hasNextPage": true, "endCursor": "<base64>" }
  }
}
```

### Node: `Delivery` (tracked parcel, possibly without an order)
`id`, `state` (`ACTIVE`/`PAST`), `status` (`DELIVERED`, `READY_FOR_PICK_UP`, …),
`name`, `customName`, `sellerName`, `deliveredAt`,
`progress { fillRatio isComplete currentStep { kind name } }`
(step kinds seen: `PREPARING`, `LABEL_CREATED`, `IN_TRANSIT`, `OUT_FOR_DELIVERY`, `COMPLETE`),
`etaInfo { formattedEtaDateAndTime }`, `exceptions[]`, `deliveryFlags[]`,
`tracker { id carrierInfo { id name imageUrl } }`, `pickupLocation`, `order`.

### Node: `Order`
`id`, `uuid`, `createdAt`, `displayStatus`, `deliveryStatus`, `paymentStatus`,
`deliveryType`, `totalItemCount`, `effectiveTotalPrice { amount currencyCode }`,
`shop { id name visualTheme { logoImage { url } } }`,
`lineItems { nodes { id image { url } } }`,
`deliveries { nodes { <Delivery fields> } }`.

## `GET https://shop.com/deliveries/<deliveryId>.data`  (detail)
Remix route-loader response in **turbo-stream** format (a flat JSON array where
objects are `{"_<keyIndex>": <valueIndex>}`; negative numbers are sentinels for
null/undefined). Decodes to `delivery` with extra fields:
`trackingCode`, `trackingUrl`, `mailClass`, `destinationPostalCode`,
`events { nodes { formattedHappenedAt message status location { description } } }`
(event statuses: `pre_transit`, `in_transit`, `out_for_delivery`, `delivered`),
`progress.steps[]`, `progress.currentStepIndex`, `tracker.carrierInfo.website`.

Order detail is likely `GET /orders/<orderId>.data` (same format, not yet checked).

## `POST https://shop.com/web/api/graphql`
Allow-listed operations only: ad-hoc queries return
`403 OPERATION_NOT_ALLOWED`. Not usable for custom queries.
