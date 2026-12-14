from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Cliente
from app.schemas import ClienteActualizar, ClienteCrear
from app.services import Conflicto
from app.services.comun import aplicar_cambios, obtener_o_404


def _email_libre(db: Session, email: str, excepto_id: int | None = None) -> None:
    existente = db.scalar(select(Cliente).where(Cliente.email == email))
    if existente is not None and existente.id != excepto_id:
        raise Conflicto(f"Ya existe un cliente con el email {email}")


def listar(db: Session, *, email: str | None = None, ciudad: str | None = None, nombre: str | None = None,
           limite: int = 50, offset: int = 0) -> Sequence[Cliente]:
    q = select(Cliente).order_by(Cliente.id).limit(limite).offset(offset)
    if email:
        q = q.where(Cliente.email == email)
    if ciudad:
        q = q.where(Cliente.ciudad == ciudad)
    if nombre:
        q = q.where(Cliente.nombre.ilike(f"%{nombre}%"))
    return db.scalars(q).all()


def obtener(db: Session, cliente_id: int) -> Cliente:
    return obtener_o_404(db, Cliente, cliente_id, "Cliente")


def crear(db: Session, datos: ClienteCrear) -> Cliente:
    _email_libre(db, datos.email)
    cliente = Cliente(**datos.model_dump())
    db.add(cliente)
    db.commit()
    return cliente


def actualizar(db: Session, cliente_id: int, datos: ClienteActualizar) -> Cliente:
    cliente = obtener(db, cliente_id)
    if datos.email is not None:
        _email_libre(db, datos.email, excepto_id=cliente_id)
    aplicar_cambios(cliente, datos)
    db.commit()
    return cliente
