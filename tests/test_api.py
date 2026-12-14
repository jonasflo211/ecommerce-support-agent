from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient


def _product_in_stock(client: TestClient, minimum: int = 2) -> dict[str, Any]:
    products = client.get("/products", params={"active": True, "limit": 200}).json()
    return next(p for p in products if p["stock"] >= minimum)


# ---------------------------------------------------------------- general


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/customers/9999", "/products/9999", "/orders/9999",
                                  "/tickets/9999", "/refunds/9999"])
def test_404_with_message(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert r.status_code == 404
    assert "does not exist" in r.json()["detail"]


def test_pagination(client: TestClient) -> None:
    first = client.get("/orders", params={"limit": 5}).json()
    second = client.get("/orders", params={"limit": 5, "offset": 5}).json()
    assert len(first) == 5
    assert {o["id"] for o in first}.isdisjoint(o["id"] for o in second)
    assert client.get("/orders", params={"limit": 0}).status_code == 422


# ---------------------------------------------------------------- customers and products


def test_create_and_update_customer(client: TestClient) -> None:
    r = client.post("/customers", json={"name": "Ana Test", "email": "ana@test.co", "city": "Cali"})
    assert r.status_code == 201
    customer = r.json()

    r = client.patch(f"/customers/{customer['id']}", json={"city": "Bogotá"})
    assert r.json()["city"] == "Bogotá"
    assert r.json()["name"] == "Ana Test"  # partial PATCH: what is not sent doesn't change


def test_duplicate_or_invalid_customer_email(client: TestClient) -> None:
    existing = client.get("/customers").json()[0]
    r = client.post("/customers", json={"name": "X", "email": existing["email"]})
    assert r.status_code == 409
    assert client.post("/customers", json={"name": "X", "email": "not-an-email"}).status_code == 422


def test_price_travels_as_exact_decimal(client: TestClient) -> None:
    r = client.post("/products", json={"sku": "TEST-1", "name": "Cable", "category": "accesorios",
                                       "price": "19999.99", "stock": 3})
    assert r.status_code == 201
    assert Decimal(r.json()["price"]) == Decimal("19999.99")
    # More than 2 decimals is not a valid amount.
    r = client.post("/products", json={"sku": "TEST-2", "name": "X", "category": "x", "price": "1.999"})
    assert r.status_code == 422


def test_deactivating_product_is_soft_delete(client: TestClient) -> None:
    product = client.get("/products").json()[0]
    assert client.delete(f"/products/{product['id']}").json()["active"] is False
    assert client.get(f"/products/{product['id']}").status_code == 200


# ---------------------------------------------------------------- orders


def test_create_order_freezes_price_and_takes_stock(client: TestClient) -> None:
    customer = client.get("/customers").json()[0]
    product = _product_in_stock(client)

    r = client.post("/orders", json={"customer_id": customer["id"], "shipping_address": "Calle 1 # 2-3",
                                     "items": [{"product_id": product["id"], "quantity": 2}]})
    assert r.status_code == 201
    order = r.json()
    assert order["status"] == "pending_payment"
    assert Decimal(order["total"]) == Decimal(product["price"]) * 2
    assert order["items"][0]["unit_price"] == product["price"]
    assert client.get(f"/products/{product['id']}").json()["stock"] == product["stock"] - 2

    # Changing the catalog price doesn't change an order that already exists.
    client.patch(f"/products/{product['id']}", json={"price": "1.00"})
    assert client.get(f"/orders/{order['id']}").json()["total"] == order["total"]


def test_order_without_stock_takes_nothing(client: TestClient) -> None:
    customer = client.get("/customers").json()[0]
    in_stock = _product_in_stock(client)
    sold_out = client.post("/products", json={"sku": "SOLD-OUT", "name": "X", "category": "x",
                                              "price": "10.00", "stock": 0}).json()

    r = client.post("/orders", json={"customer_id": customer["id"], "shipping_address": "Calle 1",
                                     "items": [{"product_id": in_stock["id"], "quantity": 1},
                                               {"product_id": sold_out["id"], "quantity": 1}]})
    assert r.status_code == 409
    # All or nothing: the first item didn't take stock either.
    assert client.get(f"/products/{in_stock['id']}").json()["stock"] == in_stock["stock"]


def test_marking_order_shipped_stores_date(client: TestClient) -> None:
    order = client.get("/orders", params={"status": "paid"}).json()[0]
    r = client.patch(f"/orders/{order['id']}", json={"status": "shipped", "carrier": "Servientrega",
                                                     "tracking_number": "SV123"})
    assert r.json()["status"] == "shipped"
    assert r.json()["shipped_at"] is not None


# ---------------------------------------------------------------- tickets


def test_ticket_lifecycle(client: TestClient) -> None:
    order = client.get("/orders").json()[0]
    r = client.post("/tickets", json={"customer_id": order["customer_id"], "order_id": order["id"],
                                      "subject": "No llega", "description": "Mi pedido no ha llegado",
                                      "category": "shipping"})
    assert r.status_code == 201
    ticket = r.json()
    assert (ticket["status"], ticket["priority"]) == ("open", "medium")

    client.post(f"/tickets/{ticket['id']}/comments", json={"author": "support", "content": "Revisando"})
    closed = client.patch(f"/tickets/{ticket['id']}", json={"status": "closed"}).json()
    assert closed["closed_at"] is not None

    reopened = client.patch(f"/tickets/{ticket['id']}", json={"status": "open"}).json()
    assert reopened["closed_at"] is None

    detail = client.get(f"/tickets/{ticket['id']}").json()
    assert [c["content"] for c in detail["comments"]] == ["Revisando"]


def test_ticket_with_another_customers_order(client: TestClient) -> None:
    order = client.get("/orders").json()[0]
    other = next(c for c in client.get("/customers").json() if c["id"] != order["customer_id"])
    r = client.post("/tickets", json={"customer_id": other["id"], "order_id": order["id"],
                                      "subject": "X", "description": "Y", "category": "other"})
    assert r.status_code == 400


def test_filter_tickets(client: TestClient) -> None:
    open_tickets = client.get("/tickets", params={"status": "open"}).json()
    assert open_tickets and all(t["status"] == "open" for t in open_tickets)
    assert client.get("/tickets", params={"status": "made_up"}).status_code == 422


# ---------------------------------------------------------------- refunds


def _delivered_order(client: TestClient, quantity: int = 1) -> dict[str, Any]:
    """Create an order and take it to delivered today, so it doesn't depend on the seed's dates."""
    customer = client.get("/customers").json()[0]
    product = _product_in_stock(client, quantity)
    order = client.post("/orders", json={"customer_id": customer["id"], "shipping_address": "Calle 1",
                                         "items": [{"product_id": product["id"], "quantity": quantity}]}).json()
    for status in ("paid", "shipped", "delivered"):
        order = client.patch(f"/orders/{order['id']}", json={"status": status}).json()
    return order


def test_refund_does_not_exceed_order_total(client: TestClient) -> None:
    order = _delivered_order(client)
    total = Decimal(order["total"])

    r = client.post("/refunds", json={"order_id": order["id"], "amount": str(total + Decimal("0.01")),
                                      "reason": "X"})
    assert r.status_code == 409

    r = client.post("/refunds", json={"order_id": order["id"], "amount": str(total), "reason": "Defectuoso"})
    assert r.status_code == 201
    assert r.json()["status"] == "requested"
    # Nothing left to refund.
    assert client.post("/refunds", json={"order_id": order["id"], "amount": "0.01",
                                         "reason": "X"}).status_code == 409


def test_refund_is_approved_only_once(client: TestClient) -> None:
    order = _delivered_order(client)
    refund = client.post("/refunds", json={"order_id": order["id"], "amount": "1.00", "reason": "Ajuste"}).json()

    assert client.post(f"/refunds/{refund['id']}/approve").json()["status"] == "approved"
    assert client.post(f"/refunds/{refund['id']}/reject").status_code == 409


def test_rejected_refund_frees_the_amount(client: TestClient) -> None:
    order = _delivered_order(client)
    full = client.post("/refunds", json={"order_id": order["id"], "amount": order["total"], "reason": "X"}).json()
    client.post(f"/refunds/{full['id']}/reject")

    r = client.post("/refunds", json={"order_id": order["id"], "amount": order["total"], "reason": "Y"})
    assert r.status_code == 201


# ---------------------------------------------------------------- business rules through the API


def test_invalid_order_transition(client: TestClient) -> None:
    order = _delivered_order(client)
    r = client.patch(f"/orders/{order['id']}", json={"status": "pending_payment"})
    assert r.status_code == 409
    assert "cannot move" in r.json()["detail"]


def test_cancelling_order_returns_stock(client: TestClient) -> None:
    customer = client.get("/customers").json()[0]
    product = _product_in_stock(client, 3)
    order = client.post("/orders", json={"customer_id": customer["id"], "shipping_address": "Calle 1",
                                         "items": [{"product_id": product["id"], "quantity": 3}]}).json()
    assert client.patch(f"/orders/{order['id']}", json={"status": "cancelled"}).status_code == 200
    assert client.get(f"/products/{product['id']}").json()["stock"] == product["stock"]


def test_shipped_order_cannot_be_cancelled(client: TestClient) -> None:
    shipped = client.get("/orders", params={"status": "shipped"}).json()[0]
    assert client.patch(f"/orders/{shipped['id']}", json={"status": "cancelled"}).status_code == 409


def test_undelivered_order_cannot_be_refunded(client: TestClient) -> None:
    paid = client.get("/orders", params={"status": "paid"}).json()[0]
    r = client.post("/refunds", json={"order_id": paid["id"], "amount": "1.00", "reason": "X"})
    assert r.status_code == 409
    assert "delivered" in r.json()["detail"]


def test_ticket_with_pending_refund_cannot_be_closed(client: TestClient) -> None:
    order = _delivered_order(client)
    ticket = client.post("/tickets", json={"customer_id": order["customer_id"], "order_id": order["id"],
                                           "subject": "Llegó roto", "description": "X",
                                           "category": "refund"}).json()
    refund = client.post("/refunds", json={"order_id": order["id"], "ticket_id": ticket["id"],
                                           "amount": "1.00", "reason": "Roto"}).json()

    assert client.patch(f"/tickets/{ticket['id']}", json={"status": "closed"}).status_code == 409
    client.post(f"/refunds/{refund['id']}/approve")
    assert client.patch(f"/tickets/{ticket['id']}", json={"status": "closed"}).status_code == 200
