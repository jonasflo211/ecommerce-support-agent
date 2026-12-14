from collections.abc import Sequence

from fastapi import APIRouter, status

from app.db.models import Cliente
from app.routers.deps import DB, Limite, Offset
from app.schemas import ClienteActualizar, ClienteCrear, ClienteOut
from app.services import clientes

router = APIRouter(prefix="/clientes", tags=["clientes"])


@router.get("", response_model=list[ClienteOut])
def listar(db: DB, email: str | None = None, ciudad: str | None = None, nombre: str | None = None,
           limite: Limite = 50, offset: Offset = 0) -> Sequence[Cliente]:
    return clientes.listar(db, email=email, ciudad=ciudad, nombre=nombre, limite=limite, offset=offset)


@router.get("/{cliente_id}", response_model=ClienteOut)
def obtener(db: DB, cliente_id: int) -> Cliente:
    return clientes.obtener(db, cliente_id)


@router.post("", response_model=ClienteOut, status_code=status.HTTP_201_CREATED)
def crear(db: DB, datos: ClienteCrear) -> Cliente:
    return clientes.crear(db, datos)


@router.patch("/{cliente_id}", response_model=ClienteOut)
def actualizar(db: DB, cliente_id: int, datos: ClienteActualizar) -> Cliente:
    return clientes.actualizar(db, cliente_id, datos)
