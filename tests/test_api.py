from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient


def _producto_con_stock(client: TestClient, minimo: int = 2) -> dict[str, Any]:
    productos = client.get("/productos", params={"activo": True, "limite": 200}).json()
    return next(p for p in productos if p["stock"] >= minimo)


def _ticket_con_pedido(client: TestClient) -> dict[str, Any]:
    return next(t for t in client.get("/tickets", params={"limite": 200}).json() if t["pedido_id"])


# ---------------------------------------------------------------- generales


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("ruta", ["/clientes/9999", "/productos/9999", "/pedidos/9999",
                                  "/tickets/9999", "/reembolsos/9999"])
def test_404_con_mensaje(client: TestClient, ruta: str) -> None:
    r = client.get(ruta)
    assert r.status_code == 404
    assert "no existe" in r.json()["detail"]


def test_paginacion(client: TestClient) -> None:
    primera = client.get("/pedidos", params={"limite": 5}).json()
    segunda = client.get("/pedidos", params={"limite": 5, "offset": 5}).json()
    assert len(primera) == 5
    assert {p["id"] for p in primera}.isdisjoint(p["id"] for p in segunda)
    assert client.get("/pedidos", params={"limite": 0}).status_code == 422


# ---------------------------------------------------------------- clientes y productos


def test_crear_y_actualizar_cliente(client: TestClient) -> None:
    r = client.post("/clientes", json={"nombre": "Ana Test", "email": "ana@test.co", "ciudad": "Cali"})
    assert r.status_code == 201
    cliente = r.json()

    r = client.patch(f"/clientes/{cliente['id']}", json={"ciudad": "Bogotá"})
    assert r.json()["ciudad"] == "Bogotá"
    assert r.json()["nombre"] == "Ana Test"  # PATCH parcial: lo no enviado no cambia


def test_email_de_cliente_duplicado_o_invalido(client: TestClient) -> None:
    existente = client.get("/clientes").json()[0]
    r = client.post("/clientes", json={"nombre": "X", "email": existente["email"]})
    assert r.status_code == 409
    assert client.post("/clientes", json={"nombre": "X", "email": "no-es-email"}).status_code == 422


def test_precio_viaja_como_decimal_exacto(client: TestClient) -> None:
    r = client.post("/productos", json={"sku": "TEST-1", "nombre": "Cable", "categoria": "accesorios",
                                        "precio": "19999.99", "stock": 3})
    assert r.status_code == 201
    assert Decimal(r.json()["precio"]) == Decimal("19999.99")
    # Más de 2 decimales no es un monto válido.
    r = client.post("/productos", json={"sku": "TEST-2", "nombre": "X", "categoria": "x", "precio": "1.999"})
    assert r.status_code == 422


def test_desactivar_producto_es_baja_logica(client: TestClient) -> None:
    producto = client.get("/productos").json()[0]
    assert client.delete(f"/productos/{producto['id']}").json()["activo"] is False
    assert client.get(f"/productos/{producto['id']}").status_code == 200


# ---------------------------------------------------------------- pedidos


def test_crear_pedido_congela_precio_y_descuenta_stock(client: TestClient) -> None:
    cliente = client.get("/clientes").json()[0]
    producto = _producto_con_stock(client)

    r = client.post("/pedidos", json={"cliente_id": cliente["id"], "direccion_envio": "Calle 1 # 2-3",
                                      "items": [{"producto_id": producto["id"], "cantidad": 2}]})
    assert r.status_code == 201
    pedido = r.json()
    assert pedido["estado"] == "pendiente_pago"
    assert Decimal(pedido["total"]) == Decimal(producto["precio"]) * 2
    assert pedido["items"][0]["precio_unitario"] == producto["precio"]
    assert client.get(f"/productos/{producto['id']}").json()["stock"] == producto["stock"] - 2

    # Cambiar el precio del catálogo no altera el pedido ya creado.
    client.patch(f"/productos/{producto['id']}", json={"precio": "1.00"})
    assert client.get(f"/pedidos/{pedido['id']}").json()["total"] == pedido["total"]


def test_pedido_sin_stock_no_descuenta_nada(client: TestClient) -> None:
    cliente = client.get("/clientes").json()[0]
    con_stock = _producto_con_stock(client)
    sin_stock = client.post("/productos", json={"sku": "AGOTADO", "nombre": "X", "categoria": "x",
                                                "precio": "10.00", "stock": 0}).json()

    r = client.post("/pedidos", json={"cliente_id": cliente["id"], "direccion_envio": "Calle 1",
                                      "items": [{"producto_id": con_stock["id"], "cantidad": 1},
                                                {"producto_id": sin_stock["id"], "cantidad": 1}]})
    assert r.status_code == 409
    # Todo o nada: el primer item tampoco descontó stock.
    assert client.get(f"/productos/{con_stock['id']}").json()["stock"] == con_stock["stock"]


def test_marcar_pedido_enviado_guarda_fecha(client: TestClient) -> None:
    pedido = client.get("/pedidos", params={"estado": "pagado"}).json()[0]
    r = client.patch(f"/pedidos/{pedido['id']}", json={"estado": "enviado", "transportadora": "Servientrega",
                                                       "numero_guia": "SV123"})
    assert r.json()["estado"] == "enviado"
    assert r.json()["enviado_en"] is not None


# ---------------------------------------------------------------- tickets


def test_ciclo_de_vida_de_ticket(client: TestClient) -> None:
    pedido = client.get("/pedidos").json()[0]
    r = client.post("/tickets", json={"cliente_id": pedido["cliente_id"], "pedido_id": pedido["id"],
                                      "asunto": "No llega", "descripcion": "Mi pedido no ha llegado",
                                      "categoria": "envio"})
    assert r.status_code == 201
    ticket = r.json()
    assert (ticket["estado"], ticket["prioridad"]) == ("abierto", "media")

    client.post(f"/tickets/{ticket['id']}/comentarios", json={"autor": "soporte", "contenido": "Revisando"})
    cerrado = client.patch(f"/tickets/{ticket['id']}", json={"estado": "cerrado"}).json()
    assert cerrado["cerrado_en"] is not None

    reabierto = client.patch(f"/tickets/{ticket['id']}", json={"estado": "abierto"}).json()
    assert reabierto["cerrado_en"] is None

    detalle = client.get(f"/tickets/{ticket['id']}").json()
    assert [c["contenido"] for c in detalle["comentarios"]] == ["Revisando"]


def test_ticket_con_pedido_de_otro_cliente(client: TestClient) -> None:
    pedido = client.get("/pedidos").json()[0]
    otro = next(c for c in client.get("/clientes").json() if c["id"] != pedido["cliente_id"])
    r = client.post("/tickets", json={"cliente_id": otro["id"], "pedido_id": pedido["id"],
                                      "asunto": "X", "descripcion": "Y", "categoria": "otro"})
    assert r.status_code == 400


def test_filtrar_tickets(client: TestClient) -> None:
    abiertos = client.get("/tickets", params={"estado": "abierto"}).json()
    assert abiertos and all(t["estado"] == "abierto" for t in abiertos)
    assert client.get("/tickets", params={"estado": "inventado"}).status_code == 422


# ---------------------------------------------------------------- reembolsos


def _pedido_entregado(client: TestClient, cantidad: int = 1) -> dict[str, Any]:
    """Crea un pedido y lo lleva hasta entregado hoy, para no depender de las fechas del seed."""
    cliente = client.get("/clientes").json()[0]
    producto = _producto_con_stock(client, cantidad)
    pedido = client.post("/pedidos", json={"cliente_id": cliente["id"], "direccion_envio": "Calle 1",
                                           "items": [{"producto_id": producto["id"], "cantidad": cantidad}]}).json()
    for estado in ("pagado", "enviado", "entregado"):
        pedido = client.patch(f"/pedidos/{pedido['id']}", json={"estado": estado}).json()
    return pedido


def test_reembolso_no_supera_el_total_del_pedido(client: TestClient) -> None:
    pedido = _pedido_entregado(client)
    total = Decimal(pedido["total"])

    r = client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": str(total + Decimal("0.01")),
                                         "motivo": "X"})
    assert r.status_code == 409

    r = client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": str(total), "motivo": "Defectuoso"})
    assert r.status_code == 201
    assert r.json()["estado"] == "solicitado"
    # Ya no queda nada por reembolsar.
    assert client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": "0.01",
                                            "motivo": "X"}).status_code == 409


def test_aprobar_reembolso_solo_una_vez(client: TestClient) -> None:
    pedido = _pedido_entregado(client)
    reembolso = client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": "1.00",
                                                 "motivo": "Ajuste"}).json()

    assert client.post(f"/reembolsos/{reembolso['id']}/aprobar").json()["estado"] == "aprobado"
    assert client.post(f"/reembolsos/{reembolso['id']}/rechazar").status_code == 409


def test_reembolso_rechazado_libera_el_monto(client: TestClient) -> None:
    pedido = _pedido_entregado(client)
    completo = client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": pedido["total"],
                                                "motivo": "X"}).json()
    client.post(f"/reembolsos/{completo['id']}/rechazar")

    r = client.post("/reembolsos", json={"pedido_id": pedido["id"], "monto": pedido["total"], "motivo": "Y"})
    assert r.status_code == 201


# ---------------------------------------------------------------- reglas de negocio vía API


def test_transicion_invalida_de_pedido(client: TestClient) -> None:
    pedido = _pedido_entregado(client)
    r = client.patch(f"/pedidos/{pedido['id']}", json={"estado": "pendiente_pago"})
    assert r.status_code == 409
    assert "no puede pasar" in r.json()["detail"]


def test_cancelar_pedido_devuelve_stock(client: TestClient) -> None:
    cliente = client.get("/clientes").json()[0]
    producto = _producto_con_stock(client, 3)
    pedido = client.post("/pedidos", json={"cliente_id": cliente["id"], "direccion_envio": "Calle 1",
                                           "items": [{"producto_id": producto["id"], "cantidad": 3}]}).json()
    assert client.patch(f"/pedidos/{pedido['id']}", json={"estado": "cancelado"}).status_code == 200
    assert client.get(f"/productos/{producto['id']}").json()["stock"] == producto["stock"]


def test_no_se_cancela_un_pedido_enviado(client: TestClient) -> None:
    enviado = client.get("/pedidos", params={"estado": "enviado"}).json()[0]
    assert client.patch(f"/pedidos/{enviado['id']}", json={"estado": "cancelado"}).status_code == 409


def test_no_se_reembolsa_un_pedido_sin_entregar(client: TestClient) -> None:
    pagado = client.get("/pedidos", params={"estado": "pagado"}).json()[0]
    r = client.post("/reembolsos", json={"pedido_id": pagado["id"], "monto": "1.00", "motivo": "X"})
    assert r.status_code == 409
    assert "entregados" in r.json()["detail"]


def test_no_se_cierra_ticket_con_reembolso_pendiente(client: TestClient) -> None:
    pedido = _pedido_entregado(client)
    ticket = client.post("/tickets", json={"cliente_id": pedido["cliente_id"], "pedido_id": pedido["id"],
                                           "asunto": "Llegó roto", "descripcion": "X",
                                           "categoria": "reembolso"}).json()
    reembolso = client.post("/reembolsos", json={"pedido_id": pedido["id"], "ticket_id": ticket["id"],
                                                 "monto": "1.00", "motivo": "Roto"}).json()

    assert client.patch(f"/tickets/{ticket['id']}", json={"estado": "cerrado"}).status_code == 409
    client.post(f"/reembolsos/{reembolso['id']}/aprobar")
    assert client.patch(f"/tickets/{ticket['id']}", json={"estado": "cerrado"}).status_code == 200
