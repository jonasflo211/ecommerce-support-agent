from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import EstadoPedido, Pedido
from app.routers.deps import DB, Limite, Offset
from app.schemas import PedidoActualizar, PedidoCrear, PedidoDetalleOut, PedidoOut
from app.services import pedidos

router = APIRouter(prefix="/pedidos", tags=["pedidos"])


@router.get("", response_model=list[PedidoOut])
def listar(db: DB, cliente_id: int | None = None, estado: EstadoPedido | None = None,
           limite: Limite = 50, offset: Offset = 0) -> Sequence[Pedido]:
    return pedidos.listar(db, cliente_id=cliente_id, estado=estado, limite=limite, offset=offset)


@router.get("/{pedido_id}", response_model=PedidoDetalleOut)
def obtener(db: DB, pedido_id: int) -> Pedido:
    return pedidos.obtener(db, pedido_id)


@router.post("", response_model=PedidoDetalleOut, status_code=status.HTTP_201_CREATED)
def crear(db: DB, datos: PedidoCrear) -> Pedido:
    return pedidos.crear(db, datos)


@router.patch("/{pedido_id}", response_model=PedidoOut)
def actualizar(db: DB, pedido_id: int, datos: PedidoActualizar) -> Pedido:
    return pedidos.actualizar(db, pedido_id, datos)
