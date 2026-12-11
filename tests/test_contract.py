"""Contract sensors: shape, buckets, and the parcels-card payload staying put."""

from __future__ import annotations

import ast
import importlib
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "custom_components" / "shop_app"

# shop_app/__init__.py imports Home Assistant. Load the pure modules under a
# stub package so these tests do not.
if "custom_components.shop_app" not in sys.modules:
    namespace = types.ModuleType("custom_components")
    namespace.__path__ = [str(ROOT / "custom_components")]
    sys.modules["custom_components"] = namespace
    package = types.ModuleType("custom_components.shop_app")
    package.__path__ = [str(SHOP)]
    package.__package__ = "custom_components.shop_app"
    sys.modules["custom_components.shop_app"] = package

contract = importlib.import_module("custom_components.shop_app.contract")
api = importlib.import_module("custom_components.shop_app.api")

NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
RECENT = (NOW - timedelta(days=2)).isoformat()
OLD = (NOW - timedelta(days=8)).isoformat()

CARD_KEYS = (
    "active",
    "out_for_delivery",
    "delivered_today",
    "problems",
    "recent",
    "last_delivered",
)
AS_DICT_KEYS = {
    "id",
    "kind",
    "state",
    "name",
    "seller",
    "carrier",
    "status",
    "step",
    "step_name",
    "progress",
    "eta",
    "delivered_at",
    "exceptions",
    "tracking_code",
    "tracking_url",
    "last_event",
    "last_event_time",
    "last_event_location",
    "carrier_logo",
    "image",
    "events",
    "latitude",
    "longitude",
    "location_name",
    "url",
}


def parcel(**kwargs):
    """A stand-in for Parcel. `url` is a property on the real dataclass."""
    data = {
        "id": "d1",
        "kind": "delivery",
        "seller": "Example Shop",
        "carrier": None,
        "status": "PREPARING",
        "step": "PREPARING",
        "exceptions": [],
        "delivered_at": None,
        "tracking_code": None,
        "contract_tracking_code": None,
        "item_titles": [],
        "pickup_point": None,
        "eta_from": None,
        "eta_to": None,
        "delivery_flags": [],
        "url": "https://shop.com/deliveries/d1",
    }
    data.update(kwargs)
    if "url" not in kwargs and "id" in kwargs:
        data["url"] = f"https://shop.com/deliveries/{kwargs['id']}"
    return types.SimpleNamespace(**data)


class ContractShapeTests(unittest.TestCase):
    def test_carrierless_preparing_uses_delivery_id_and_drops_fake_delivery_time(self):
        row = contract.parcel_to_contract(
            parcel(
                id="prep-1",
                status="PREPARING",
                step="PREPARING",
                delivered_at="2026-12-11T08:00:00+00:00",
                eta="Arriving today by 8pm",
                name="Parcel",
                item_titles=["Parcel"],
            )
        )
        self.assertEqual(list(row), list(contract.CONTRACT_KEYS))
        self.assertEqual(row["carrier"], "Shop")
        self.assertEqual(row["barcode"], "prep-1")
        self.assertEqual(row["status"], "registered")
        self.assertFalse(row["delivered"])
        self.assertIsNone(row["delivered_at"])
        self.assertIsNone(row["planned_from"])
        self.assertIsNone(row["planned_to"])
        self.assertIsNone(row["contents"])
        self.assertIsNone(row["history"])
        self.assertIsNone(row["weight"])
        self.assertIsNone(row["dimensions"])
        self.assertEqual(row["sender"], "Example Shop")
        self.assertFalse(row["pickup"])

    def test_courier_without_tracking_number_is_omitted(self):
        self.assertIsNone(
            contract.parcel_to_contract(
                parcel(id="u1", carrier="UPS", status="IN_TRANSIT", step="IN_TRANSIT")
            )
        )
        self.assertIsNone(
            contract.parcel_to_contract(
                parcel(
                    id="u2",
                    carrier="UPS",
                    status="IN_TRANSIT",
                    tracking_code="   ",
                )
            )
        )

    def test_courier_with_tracking_keeps_the_courier_name(self):
        row = contract.parcel_to_contract(
            parcel(
                id="u1",
                carrier=" UPS ",
                status="IN_TRANSIT",
                step="IN_TRANSIT",
                tracking_code=" 1Z999 ",
                item_titles=["  Blue   shirt ", "Hat", "Blue shirt", "Parcel"],
            )
        )
        self.assertEqual(row["carrier"], "UPS")
        self.assertEqual(row["barcode"], "1Z999")
        self.assertEqual(row["contents"], "Blue shirt; Hat")
        self.assertEqual(row["status"], "in_transit")

    def test_contents_never_empty_and_cap_at_120(self):
        self.assertIsNone(contract.join_contents(["", "  ", "Parcel"]))
        long = contract.join_contents(["A" * 200])
        self.assertEqual(len(long), 120)
        self.assertTrue(long.strip())

    def test_ready_for_pickup_status_and_step(self):
        for kwargs in (
            {"status": "READY_FOR_PICK_UP", "step": "COMPLETE"},
            {"status": None, "step": "READY_FOR_PICKUP"},
        ):
            row = contract.parcel_to_contract(parcel(id="p", **kwargs))
            self.assertEqual(row["status"], "at_pickup_point")
            self.assertTrue(row["pickup"])
            self.assertIsNone(row["planned_from"])
            self.assertIsNone(row["planned_to"])

    def test_pickup_point_and_flag_are_en_route_until_arrival(self):
        row = contract.parcel_to_contract(
            parcel(
                id="p",
                status="IN_TRANSIT",
                step="IN_TRANSIT",
                pickup_point="  Front   desk locker ",
                eta_from="2026-12-12T15:00:00Z",
                eta_to="2026-12-12T18:00:00Z",
            )
        )
        self.assertTrue(row["pickup"])
        self.assertEqual(row["pickup_point"], "Front desk locker")
        self.assertEqual(row["planned_from"], "2026-12-12T15:00:00Z")
        self.assertEqual(row["planned_to"], "2026-12-12T18:00:00Z")
        flagged = contract.parcel_to_contract(
            parcel(id="f", status="LABEL_CREATED", delivery_flags=["LOCAL_PICKUP"])
        )
        self.assertTrue(flagged["pickup"])
        self.assertEqual(flagged["status"], "registered")
        ignored = contract.parcel_to_contract(
            parcel(id="s", status="LABEL_CREATED", delivery_flags=["SIGNATURE"])
        )
        self.assertFalse(ignored["pickup"])

    def test_iso_window_is_cleared_once_delivered_or_at_pickup(self):
        delivered = contract.parcel_to_contract(
            parcel(
                status="DELIVERED",
                step="COMPLETE",
                delivered_at=RECENT,
                eta_from="2026-12-12T15:00:00+00:00",
                tracking_code="1Z",
                carrier="FedEx",
            )
        )
        self.assertTrue(delivered["delivered"])
        self.assertEqual(delivered["delivered_at"], RECENT)
        self.assertIsNone(delivered["planned_from"])
        self.assertIsNone(delivered["planned_to"])
        self.assertEqual(delivered["carrier"], "FedEx")

    def test_display_eta_is_not_a_window(self):
        self.assertEqual(
            contract.extract_eta_window(
                {
                    "deliveredAt": "2026-12-12T10:00:00Z",
                    "etaInfo": {"formattedEtaDateAndTime": "Today by 8pm"},
                }
            ),
            (None, None),
        )
        self.assertEqual(
            contract.extract_eta_window(
                {
                    "etaInfo": {
                        "formattedEtaDateAndTime": "Today by 8pm",
                        "startsAt": "2026-12-12T15:00:00Z",
                        "endsAt": "2026-12-12T18:00:00Z",
                    }
                }
            ),
            ("2026-12-12T15:00:00Z", "2026-12-12T18:00:00Z"),
        )
        start, end = contract.planned_window("2026-12-12T15:00:00Z", None)
        self.assertEqual(start, "2026-12-12T15:00:00Z")
        self.assertEqual(end, "2026-12-12T23:59:59+00:00")
        self.assertIsNone(contract.parse_iso("Arriving today by 8pm"))

    def test_problem_and_in_store(self):
        problem = contract.parcel_to_contract(
            parcel(
                status="IN_TRANSIT",
                exceptions=["Address issue"],
                delivered_at=RECENT,
            )
        )
        self.assertEqual(problem["status"], "problem")
        self.assertIsNone(problem["delivered_at"])
        failed = contract.parcel_to_contract(
            parcel(status="DELIVERY_NOT_COMPLETED", step="IN_TRANSIT")
        )
        self.assertEqual(failed["status"], "problem")
        self.assertIsNone(
            contract.parcel_to_contract(parcel(status="PURCHASED_IN_STORE"))
        )
        # Delivered wins over a leftover exception list.
        done = contract.parcel_to_contract(
            parcel(status="DELIVERED", exceptions=["Earlier delay"], delivered_at=RECENT)
        )
        self.assertEqual(done["status"], "delivered")
        self.assertEqual(done["delivered_at"], RECENT)

    def test_complete_step_is_delivered_only_without_another_status(self):
        self.assertEqual(
            contract.resolve_status(None, "COMPLETE", []),
            "delivered",
        )
        self.assertEqual(
            contract.resolve_status("IN_TRANSIT", "COMPLETE", []),
            "in_transit",
        )

    def test_account_buckets(self):
        active = [
            parcel(id="a", status="READY_FOR_PICK_UP", step="READY_FOR_PICKUP"),
            parcel(id="b", status="READY_FOR_PICK_UP", step="PREPARING"),
            parcel(
                id="c",
                status="PREPARING",
                step="PREPARING",
                delivered_at=RECENT,
                eta="Tomorrow",
            ),
            parcel(id="d", status="LABEL_CREATED", delivered_at=RECENT),
        ]
        recent = [
            parcel(
                id="u",
                status="DELIVERED",
                carrier="UPS",
                delivered_at=RECENT,
                contract_tracking_code="1Z999",
                item_titles=["Mug"],
            ),
            parcel(
                id="s",
                status="DELIVERED",
                carrier="USPS",
                delivered_at=RECENT,
                tracking_code="940011189922",
            ),
            parcel(
                id="f",
                status="DELIVERED",
                carrier="FedEx",
                delivered_at=RECENT,
                contract_tracking_code="7489",
            ),
            parcel(
                id="old",
                status="DELIVERED",
                carrier="UPS",
                delivered_at=OLD,
                contract_tracking_code="1ZOLD",
            ),
            parcel(
                id="blank",
                status="DELIVERED",
                carrier="UPS",
                delivered_at=RECENT,
            ),
            parcel(id="store", status="PURCHASED_IN_STORE", carrier="UPS", tracking_code="1ZSTORE"),
        ]
        buckets = contract.contract_buckets(active, recent, now=NOW)
        incoming = buckets["incoming_parcels"]
        self.assertEqual([row["barcode"] for row in incoming], ["a", "b", "c", "d"])
        self.assertTrue(all(row["carrier"] == "Shop" for row in incoming))
        self.assertTrue(all(row["delivered_at"] is None for row in incoming))
        self.assertTrue(
            all(row["planned_from"] is None and row["planned_to"] is None for row in incoming)
        )
        self.assertEqual(
            [row["barcode"] for row in buckets["awaiting_pickup"]],
            ["a", "b"],
        )
        self.assertEqual(buckets["en_route_to_pickup_point"], [])
        delivered = buckets["delivered_parcels"]
        self.assertEqual(
            {(row["carrier"], row["barcode"]) for row in delivered},
            {("UPS", "1Z999"), ("USPS", "940011189922"), ("FedEx", "7489")},
        )
        ups = next(row for row in delivered if row["barcode"] == "1Z999")
        self.assertEqual(ups["contents"], "Mug")
        self.assertNotIn("1ZOLD", {row["barcode"] for row in delivered})
        self.assertNotIn(None, {row["barcode"] for row in delivered})

    def test_two_courier_parcels_without_barcodes_are_not_emitted(self):
        active = [
            parcel(id="1", carrier="UPS", status="IN_TRANSIT", step="IN_TRANSIT"),
            parcel(id="2", carrier="UPS", status="OUT_FOR_DELIVERY", step="OUT_FOR_DELIVERY"),
        ]
        buckets = contract.contract_buckets(active, [], now=NOW)
        self.assertEqual(buckets["incoming_parcels"], [])

    def test_same_barcode_collapses_and_en_route_excludes_pickup_point(self):
        active = [
            parcel(
                id="1",
                carrier="UPS",
                status="IN_TRANSIT",
                tracking_code="1ZSAME",
                pickup_point="Locker",
            ),
            parcel(
                id="2",
                carrier="ups",
                status="OUT_FOR_DELIVERY",
                tracking_code="1ZSAME",
            ),
            parcel(id="3", status="READY_FOR_PICK_UP", pickup_point="Store"),
        ]
        buckets = contract.contract_buckets(active, [], now=NOW)
        incoming = buckets["incoming_parcels"]
        self.assertEqual(len(incoming), 2)
        en_route = buckets["en_route_to_pickup_point"]
        self.assertEqual([row["barcode"] for row in en_route], ["1ZSAME"])
        self.assertEqual(
            [row["barcode"] for row in buckets["awaiting_pickup"]],
            ["3"],
        )

    def test_tracking_fetch_is_only_recent_delivered_courier_mail(self):
        preparing = parcel(
            id="p",
            status="PREPARING",
            carrier="UPS",
            delivered_at=RECENT,
        )
        carrierless = parcel(id="c", status="DELIVERED", delivered_at=RECENT)
        ups = parcel(id="u", status="DELIVERED", carrier="UPS", delivered_at=RECENT)
        old = parcel(id="o", status="DELIVERED", carrier="UPS", delivered_at=OLD)
        have = parcel(
            id="h",
            status="DELIVERED",
            carrier="FedEx",
            delivered_at=RECENT,
            tracking_code="999",
        )
        order = parcel(
            id="ord",
            kind="order",
            status="DELIVERED",
            carrier="UPS",
            delivered_at=RECENT,
        )
        got = contract.tracking_fetch_candidates(
            [], [preparing, carrierless, ups, old, have, order], now=NOW
        )
        self.assertEqual([item.id for item in got], ["u"])


class CardPayloadTests(unittest.TestCase):
    def test_sensor_keys_keep_the_card_sensors_and_add_contract_ones(self):
        tree = ast.parse((SHOP / "sensor.py").read_text())
        keys = [
            node.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.keyword)
            and node.arg == "key"
            and isinstance(node.value, ast.Constant)
        ]
        self.assertEqual(keys, [*CARD_KEYS, *contract.CONTRACT_BUCKET_KEYS])
        source = (SHOP / "sensor.py").read_text()
        self.assertIn('self._attr_unique_id = f"{entry.unique_id}_{description.key}"', source)

    def test_as_dict_ignores_contract_only_fields(self):
        node = {
            "__typename": "Delivery",
            "id": "del-1",
            "state": "ACTIVE",
            "status": "PREPARING",
            "name": "Parcel",
            "deliveredAt": RECENT,
            "etaInfo": {"formattedEtaDateAndTime": "Today by 8pm"},
            "exceptions": [],
            "progress": {"currentStep": {"kind": "PREPARING", "name": "Preparing"}},
            "tracker": {"carrierInfo": {}},
            "lineItems": {"nodes": [{"title": "  Blue   shirt "}, {"name": "Hat"}]},
        }
        parsed = api.parcels_from_nodes([node])[0]
        self.assertEqual(set(parsed.as_dict()), AS_DICT_KEYS)
        self.assertEqual(parsed.as_dict()["eta"], "Today by 8pm")
        self.assertEqual(parsed.as_dict()["delivered_at"], RECENT)
        self.assertIsNone(parsed.as_dict()["tracking_code"])
        self.assertNotIn("item_titles", parsed.as_dict())
        self.assertEqual(parsed.item_titles, ["Blue   shirt", "Hat"])
        row = contract.parcel_to_contract(parsed)
        self.assertEqual(row["contents"], "Blue shirt; Hat")
        self.assertIsNone(row["planned_from"])
        self.assertIsNone(row["delivered_at"])
        self.assertEqual(row["carrier"], "Shop")
        self.assertEqual(row["barcode"], "del-1")

    def test_detail_absorb_does_not_change_the_card_dict(self):
        parsed = api.parcels_from_nodes(
            [
                {
                    "__typename": "Delivery",
                    "id": "del-2",
                    "state": "PAST",
                    "status": "DELIVERED",
                    "deliveredAt": RECENT,
                    "tracker": {"carrierInfo": {"name": "UPS"}},
                    "etaInfo": {"formattedEtaDateAndTime": "Delivered"},
                }
            ]
        )[0]
        before = parsed.as_dict()
        api.absorb_contract_detail(
            parsed,
            {
                "tracker": {"trackingCode": "1ZABC", "trackingUrl": "https://ups.example/1ZABC"},
                "etaInfo": {
                    "formattedEtaDateAndTime": "Delivered",
                    "startsAt": "2026-12-09T15:00:00Z",
                    "endsAt": "2026-12-09T18:00:00Z",
                },
                "order": {"lineItems": {"nodes": [{"title": "Mug"}]}},
                "pickupLocation": {"name": "Locker 4"},
                "events": {"nodes": [{"message": "Delivered", "formattedHappenedAt": "Tue"}]},
            },
        )
        self.assertEqual(parsed.as_dict(), before)
        self.assertIsNone(parsed.tracking_code)
        self.assertEqual(parsed.events, [])
        self.assertEqual(parsed.contract_tracking_code, "1ZABC")
        self.assertEqual(parsed.item_titles, ["Mug"])
        row = contract.parcel_to_contract(parsed)
        self.assertEqual(row["carrier"], "UPS")
        self.assertEqual(row["barcode"], "1ZABC")
        self.assertEqual(row["contents"], "Mug")
        self.assertIsNone(row["planned_from"])
        self.assertIsNone(row["history"])

    def test_share_copies_tracking_without_writing_the_card_field(self):
        card = api.Parcel(
            id="same",
            kind="delivery",
            name="Parcel",
            seller=None,
            carrier="UPS",
            carrier_id=None,
            status="IN_TRANSIT",
            state="ACTIVE",
            step="IN_TRANSIT",
            step_name=None,
            progress=None,
            eta="Today",
            delivered_at=None,
        )
        card.tracking_code = "1ZCARD"
        recent = api.Parcel(
            id="same",
            kind="delivery",
            name="Parcel",
            seller=None,
            carrier="UPS",
            carrier_id=None,
            status="DELIVERED",
            state="PAST",
            step="COMPLETE",
            step_name=None,
            progress=None,
            eta=None,
            delivered_at=RECENT,
        )
        before = recent.as_dict()
        api._share_contract_fields([card], [recent])
        self.assertEqual(recent.as_dict(), before)
        self.assertIsNone(recent.tracking_code)
        self.assertEqual(recent.contract_tracking_code, "1ZCARD")
        self.assertEqual(
            contract.tracking_fetch_candidates([card], [recent], now=NOW),
            [],
        )


if __name__ == "__main__":
    unittest.main()
