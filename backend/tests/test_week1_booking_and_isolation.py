import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


async def _register_salon(client: AsyncClient, email: str, name: str) -> tuple[str, str]:
    res = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "business_name": name,
            "timezone": "UTC",
        },
    )
    assert res.status_code == 201
    data = res.json()
    return data["access_token"], data["business_id"]


async def _setup_catalog(client: AsyncClient, token: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}

    # Open all 7 days 09:00-18:00 UTC for deterministic test runs
    hours_payload = [
        {"weekday": w, "open_time": "09:00:00", "close_time": "18:00:00", "is_closed": False}
        for w in range(7)
    ]
    res = await client.put("/api/v1/businesses/me/hours", json=hours_payload, headers=headers)
    assert res.status_code == 200

    svc = (
        await client.post(
            "/api/v1/services",
            json={"name": "Haircut", "duration_minutes": 30, "price": "500.00", "buffer_minutes": 0},
            headers=headers,
        )
    ).json()

    staff = (
        await client.post(
            "/api/v1/staff",
            json={"name": "Alex", "resource_type": "stylist"},
            headers=headers,
        )
    ).json()

    assign = await client.post(
        f"/api/v1/staff/{staff['id']}/services/{svc['id']}",
        headers=headers,
    )
    assert assign.status_code == 204

    customer = (
        await client.post(
            "/api/v1/customers",
            json={"name": "Priya", "normalized_contact": f"+9199{uuid4().hex[:8]}"},
            headers=headers,
        )
    ).json()

    return {"service_id": svc["id"], "staff_id": staff["id"], "customer_id": customer["id"]}


@pytest.mark.asyncio
async def test_concurrent_booking_idempotency_and_tenant_isolation() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        token_a, _ = await _register_salon(client, f"owner_a_{uuid4().hex[:6]}@salon.test", "Salon A")
        token_b, _ = await _register_salon(client, f"owner_b_{uuid4().hex[:6]}@salon.test", "Salon B")

        cat_a = await _setup_catalog(client, token_a)
        headers_a = {"Authorization": f"Bearer {token_a}"}
        headers_b = {"Authorization": f"Bearer {token_b}"}

        # Pick tomorrow at 10:00 UTC
        tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )

        # 1. Two concurrent booking requests for the same staff & time -> one 201, one 409
        req1 = client.post(
            "/api/v1/bookings",
            json={**cat_a, "starts_at": tomorrow.isoformat(), "idempotency_key": f"idem-{uuid4().hex}"},
            headers=headers_a,
        )
        req2 = client.post(
            "/api/v1/bookings",
            json={**cat_a, "starts_at": tomorrow.isoformat(), "idempotency_key": f"idem-{uuid4().hex}"},
            headers=headers_a,
        )
        r1, r2 = await asyncio.gather(req1, req2)
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [201, 409]

        # 2. Idempotency replay returns the exact same booking without conflict
        idem_key = f"idem-replay-{uuid4().hex}"
        slot2 = tomorrow + timedelta(hours=1)
        first = await client.post(
            "/api/v1/bookings",
            json={**cat_a, "starts_at": slot2.isoformat(), "idempotency_key": idem_key},
            headers=headers_a,
        )
        replay = await client.post(
            "/api/v1/bookings",
            json={**cat_a, "starts_at": slot2.isoformat(), "idempotency_key": idem_key},
            headers=headers_a,
        )
        assert first.status_code == 201
        assert replay.status_code == 201
        assert first.json()["id"] == replay.json()["id"]

        # 3. Cross-tenant negative test: Tenant B cannot see or cancel Tenant A's booking
        booking_id = first.json()["id"]
        b_list = await client.get("/api/v1/bookings", headers=headers_b)
        assert b_list.status_code == 200
        assert all(b["id"] != booking_id for b in b_list.json())

        b_cancel = await client.post(
            f"/api/v1/bookings/{booking_id}/cancel",
            json={"reason": "hijack"},
            headers=headers_b,
        )
        assert b_cancel.status_code == 404
