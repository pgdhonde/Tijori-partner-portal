"""M4 information and document requests end to end (T-086–T-088, T-097)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.bootstrap import Services
from app.core.clock import utcnow
from tests.support.auth import CustomerIdP
from tests.support.sharing import Client, World, approve_each_item, make_world
from tests.support.zk_client import ReferenceCustomer

pytestmark = pytest.mark.usefixtures("clean_db")


@pytest.fixture
async def world(client: Client, services: Services, customer_idp: CustomerIdP) -> World:
    return await make_world(client, services, customer_idp)


def request_body(w: World, **over: Any) -> dict[str, Any]:
    return {
        "family_id": w.link,
        "category_code": "PROPERTY",
        "items": [
            {"kind": "FIELD", "field_code": "property.lawyer_contact"},
            {
                "kind": "DOCUMENT",
                "document_type_code": "PROPERTY_INSURANCE_POLICY",
                "period_from": "2025-04-01",
                "period_to": "2026-03-31",
                "accepted_formats": ["PDF", "JPEG"],
            },
        ],
        "purpose_code": "READINESS_REVIEW",
        "purpose_detail": "Annual continuity review",
        "due_at": (utcnow() + timedelta(days=14)).isoformat(),
        "priority": "HIGH",
        "message": "Please share <b>these</b>",
        "consent": {"permission_types": ["VIEW"], "duration_type": "30D", "recipients": [w.advisor.user_id]},
        **over,
    }


async def create(
    client: Client, w: World, key: str = "req-0001", path: str = "/api/v1/partner/requests", **over: Any
) -> Any:
    return await client.post(
        path, headers={**w.advisor.h, "Idempotency-Key": key}, json=request_body(w, **over)
    )


async def sent_request(client: Client, w: World) -> dict[str, Any]:
    r = await create(client, w)
    assert r.status_code == 201, r.text
    s = await client.post(f"/api/v1/partner/requests/{r.json()['id']}/send", headers=w.advisor.h)
    assert s.status_code == 200, s.text
    return dict(s.json())


async def test_create_and_read(client: Client, world: World) -> None:
    sent = request_body(world)
    headers = {**world.advisor.h, "Idempotency-Key": "req-0001"}
    r = await client.post("/api/v1/partner/requests", headers=headers, json=sent)
    assert r.status_code == 201, r.text
    body = r.json()
    assert r.headers["etag"] == '"1"'
    assert body["status"] == "DRAFT"
    assert body["kind"] == "MIXED"
    assert body["request_no"] == f"REQ-{utcnow().year}-000001"
    assert body["message"] == "Please share <b>these</b>"  # stored as plain text; clients escape
    assert [(i["kind"], i["label"]) for i in body["items"]] == [
        ("FIELD", "Lawyer"),
        ("DOCUMENT", "Property insurance policy"),
    ]
    assert body["items"][1]["document"]["accepted_formats"] == ["PDF", "JPEG"]
    replay = await client.post("/api/v1/partner/requests", headers=headers, json=sent)
    assert replay.json()["id"] == body["id"]  # same key and body: the stored response
    second = await create(client, world, key="req-0002")
    assert second.json()["request_no"].endswith("000002")

    listed = (await client.get("/api/v1/partner/requests", headers=world.advisor.h)).json()["data"]
    assert [(x["items_total"], x["items_done"]) for x in listed] == [(2, 0), (2, 0)]
    assert (await client.get("/api/v1/partner/documents/requests", headers=world.advisor.h)).json()[
        "data"
    ] == []
    one = await client.get(f"/api/v1/partner/requests/{body['id']}", headers=world.advisor.h)
    assert one.json()["id"] == body["id"]


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"items": [{"kind": "FIELD", "field_code": "insurance.policy_number"}]}, "items.0.field_code"),
        ({"items": [{"kind": "DOCUMENT", "document_type_code": "PAN_CARD"}]}, "items.0.document_type_code"),
        ({"due_at": (utcnow() - timedelta(days=1)).isoformat()}, "due_at"),
        ({"items": [{"kind": "FIELD", "field_code": "property.address"}] * 2}, "items.1"),
        ({"kind": "INFORMATION"}, "kind"),
        ({"category_code": "NOPE"}, "category_code"),
    ],
)
async def test_create_validation(client: Client, world: World, over: dict[str, Any], field: str) -> None:
    r = await create(client, world, **over)
    assert r.status_code == 422, r.text
    assert r.json()["errors"][0]["field"] == field


async def test_document_requests_hold_documents_only(client: Client, world: World) -> None:
    r = await create(client, world, path="/api/v1/partner/documents/requests")
    assert r.status_code == 422
    ok = await create(
        client,
        world,
        key="doc-0001",
        path="/api/v1/partner/documents/requests",
        items=[{"kind": "DOCUMENT", "document_type_code": "SALE_DEED"}],
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["kind"] == "DOCUMENT"
    listed = (await client.get("/api/v1/partner/documents/requests", headers=world.advisor.h)).json()["data"]
    assert [x["id"] for x in listed] == [ok.json()["id"]]


async def test_open_request_cap(client: Client, world: World) -> None:
    for n in range(25):
        assert (await create(client, world, key=f"cap-{n:04d}")).status_code == 201
    r = await create(client, world, key="cap-9999")
    assert (r.status_code, r.json()["code"]) == (422, "OPEN_REQUEST_LIMIT_REACHED")


async def test_patch_needs_if_match(client: Client, world: World) -> None:
    created = (await create(client, world)).json()
    url = f"/api/v1/partner/requests/{created['id']}"
    assert (await client.patch(url, headers=world.advisor.h, json={"priority": "LOW"})).status_code == 428
    stale = await client.patch(url, headers={**world.advisor.h, "If-Match": '"7"'}, json={"priority": "LOW"})
    assert (stale.status_code, stale.json()["code"]) == (409, "CONFLICT_VERSION")
    ok = await client.patch(url, headers={**world.advisor.h, "If-Match": '"1"'}, json={"priority": "LOW"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["priority"] == "LOW"
    assert ok.headers["etag"] == '"2"'
    close = await client.patch(url, headers={**world.advisor.h, "If-Match": '"2"'}, json={"status": "CLOSED"})
    assert (close.status_code, close.json()["code"]) == (409, "CONFLICT_STATE")  # DRAFT cannot close


async def test_full_lifecycle(client: Client, customer_client: Client, world: World) -> None:
    w = world
    req = await sent_request(client, w)
    assert req["status"] == "SENT"
    consent_id = req["consent_request_id"]
    consent = (
        await client.get(f"/api/v1/partner/permissions/requests/{consent_id}", headers=w.advisor.h)
    ).json()
    assert [(i["scope_level"], i["attribute_code"]) for i in consent["items"]] == [
        ("ATTRIBUTE", "property.lawyer_contact"),
        ("CATEGORY", None),  # documents: the family narrows to the ones it picks
    ]

    [seen] = (await customer_client.get("/api/v1/app/partner-requests", headers=w.customer)).json()["data"]
    assert (seen["organisation_name"], seen["status"]) == ("Rao & Co", "SENT")
    viewed = await customer_client.post(
        f"/api/v1/app/partner-requests/{req['id']}/viewed", headers=w.customer
    )
    assert viewed.json()["status"] == "VIEWED"

    decided, shares = await approve_each_item(customer_client, w, consent_id, ReferenceCustomer())
    assert decided.status_code == 200, decided.text
    items = [i["id"] for i in seen["items"]]
    url = f"/api/v1/app/partner-requests/{req['id']}/respond"
    partial = await customer_client.post(
        url, headers=w.customer, json={"items": [{"item_id": items[0], "share_id": shares[0]}]}
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["status"] == "PARTIALLY_COMPLETED"
    full = await customer_client.post(
        url, headers=w.customer, json={"items": [{"item_id": items[1], "share_id": shares[1]}]}
    )
    assert full.json()["status"] == "SUBMITTED"

    partner_view = (await client.get(f"/api/v1/partner/requests/{req['id']}", headers=w.advisor.h)).json()
    assert [len(i["responses"]) for i in partner_view["items"]] == [1, 1]
    assert partner_view["items"][0]["responses"][0]["share_id"] == shares[0]

    review = f"/api/v1/partner/requests/{req['id']}/review"
    no_comment = await client.post(
        review,
        headers=w.advisor.h,
        json={"items": [{"item_id": items[1], "decision": "NEEDS_CLARIFICATION"}]},
    )
    assert no_comment.status_code == 422
    r = await client.post(
        review,
        headers=w.advisor.h,
        json={
            "items": [
                {"item_id": items[0], "decision": "ACCEPTED"},
                {"item_id": items[1], "decision": "NEEDS_CLARIFICATION", "comment": "Page 2 is missing"},
            ]
        },
    )
    assert r.json()["status"] == "NEEDS_CLARIFICATION"
    assert r.json()["comments"][0]["body"] == "Page 2 is missing"

    again = await customer_client.post(
        url, headers=w.customer, json={"items": [{"item_id": items[1], "share_id": shares[1]}]}
    )
    assert again.json()["status"] == "SUBMITTED"
    accepted = await client.post(
        review, headers=w.advisor.h, json={"items": [{"item_id": items[1], "decision": "ACCEPTED"}]}
    )
    assert accepted.json()["status"] == "ACCEPTED"
    version = accepted.headers["etag"]
    closed = await client.patch(
        f"/api/v1/partner/requests/{req['id']}",
        headers={**w.advisor.h, "If-Match": version},
        json={"status": "CLOSED"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "CLOSED"
    grants = (await client.get("/api/v1/partner/permissions/mine", headers=w.advisor.h)).json()["data"]
    assert grants
    assert {g["status"] for g in grants} == {"ACTIVE"}  # closing does not revoke (REQ-DREQ-006)


async def test_respond_rejects_foreign_shares(client: Client, customer_client: Client, world: World) -> None:
    w = world
    req = await sent_request(client, w)
    other = await client.post(
        "/api/v1/partner/permissions/request",
        headers={**w.advisor.h, "Idempotency-Key": "cons-other"},
        json={
            "family_id": w.link,
            "items": [{"scope_level": "CATEGORY", "category_code": "PROPERTY", "permission_types": ["VIEW"]}],
            "purpose_code": "READINESS_REVIEW",
            "duration_type": "7D",
            "recipients": [w.advisor.user_id],
        },
    )
    _, shares = await approve_each_item(customer_client, w, other.json()["id"], ReferenceCustomer())
    item = (
        await customer_client.get(f"/api/v1/app/partner-requests/{req['id']}", headers=w.customer)
    ).json()["items"][0]
    r = await customer_client.post(
        f"/api/v1/app/partner-requests/{req['id']}/respond",
        headers=w.customer,
        json={"items": [{"item_id": item["id"], "share_id": shares[0]}]},
    )
    assert r.status_code == 404  # a share released under another consent


async def test_cancel_takes_the_consent_with_it(
    client: Client, customer_client: Client, world: World
) -> None:
    req = await sent_request(client, world)
    r = await client.post(f"/api/v1/partner/requests/{req['id']}/cancel", headers=world.advisor.h)
    assert r.json()["status"] == "CANCELLED"
    consent = (
        await client.get(
            f"/api/v1/partner/permissions/requests/{req['consent_request_id']}", headers=world.advisor.h
        )
    ).json()
    assert consent["status"] == "CANCELLED"
    assert (
        await client.post(f"/api/v1/partner/requests/{req['id']}/send", headers=world.advisor.h)
    ).status_code == 409


async def test_drafts_are_invisible_to_the_family(
    client: Client, customer_client: Client, world: World
) -> None:
    created = (await create(client, world)).json()
    assert (await customer_client.get("/api/v1/app/partner-requests", headers=world.customer)).json()[
        "data"
    ] == []
    r = await customer_client.get(f"/api/v1/app/partner-requests/{created['id']}", headers=world.customer)
    assert r.status_code == 404


async def test_illegal_transitions(client: Client, world: World) -> None:
    created = (await create(client, world)).json()
    review = await client.post(
        f"/api/v1/partner/requests/{created['id']}/review",
        headers=world.advisor.h,
        json={"items": [{"item_id": created["items"][0]["id"], "decision": "ACCEPTED"}]},
    )
    assert (review.status_code, review.json()["code"]) == (409, "CONFLICT_STATE")


async def test_comments_both_ways(client: Client, customer_client: Client, world: World) -> None:
    req = await sent_request(client, world)
    r = await client.post(
        f"/api/v1/partner/requests/{req['id']}/comments",
        headers=world.advisor.h,
        json={"body": "Any update?"},
    )
    assert r.status_code == 200, r.text
    c = await customer_client.post(
        f"/api/v1/app/partner-requests/{req['id']}/comments",
        headers=world.customer,
        json={"body": "Tomorrow"},
    )
    assert [(x["author_type"], x["body"]) for x in c.json()["comments"]] == [
        ("PARTNER_USER", "Any update?"),
        ("CUSTOMER", "Tomorrow"),
    ]
    assert c.json()["comments"][0]["author_name"] == "Adv"


async def test_catalog_lists_codes_and_allowed_purposes(client: Client, world: World) -> None:
    cat = (await client.get("/api/v1/partner/catalog", headers=world.advisor.h)).json()
    assert {"code": "PROPERTY", "label": "Property"} in cat["categories"]
    assert any(f["code"] == "property.lawyer_contact" for f in cat["fields"])
    codes = {p["code"] for p in cat["purposes"]}
    assert "TAX_FILING" in codes  # a chartered accountant
    assert "LEGAL_ADVICE" not in codes
    assert cat["durations"] == ["24H", "7D", "30D", "90D", "CUSTOM"]
