from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import AccionLog, Cliente, Comentario, EstadoTicket, PrioridadTicket, Ticket
from app.db.session import crear_engine
from scripts.seed import seed


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = crear_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def test_ticket_valores_por_defecto(session: Session) -> None:
    cliente = Cliente(nombre="Test", email="t@test.co")
    ticket = Ticket(titulo="X", descripcion="Y", categoria="bug", cliente=cliente)
    session.add(ticket)
    session.commit()

    assert ticket.estado == EstadoTicket.ABIERTO
    assert ticket.prioridad == PrioridadTicket.MEDIA
    assert ticket.creado_en is not None
    assert ticket.cerrado_en is None


def test_borrar_ticket_borra_sus_comentarios(session: Session) -> None:
    ticket = Ticket(titulo="X", descripcion="Y", categoria="bug", cliente=Cliente(nombre="T", email="t@t.co"))
    ticket.comentarios.append(Comentario(autor="a", contenido="c"))
    session.add(ticket)
    session.commit()

    session.delete(ticket)
    session.commit()
    assert session.scalar(select(func.count(Comentario.id))) == 0


def test_ticket_requiere_cliente_existente(session: Session) -> None:
    session.add(Ticket(titulo="X", descripcion="Y", categoria="bug", cliente_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


def test_acciones_log_guarda_parametros_json(session: Session) -> None:
    session.add(AccionLog(accion="cerrar_ticket", ticket_id=1, parametros={"motivo": "resuelto"}))
    session.commit()
    log = session.scalars(select(AccionLog)).one()
    assert log.parametros == {"motivo": "resuelto"}
    assert log.exito is True


def test_seed_es_determinista_y_consistente(engine: Engine) -> None:
    def resumen() -> list[tuple[str, str, str]]:
        with Session(engine) as s:
            return [(t.titulo, t.estado, t.prioridad) for t in s.scalars(select(Ticket).order_by(Ticket.id))]

    with Session(engine) as s:
        seed(s, n_tickets=20)
        assert s.scalar(select(func.count(Ticket.id))) == 20
        for t in s.scalars(select(Ticket)):
            assert (t.cerrado_en is not None) == (t.estado == EstadoTicket.CERRADO)
            assert (t.asignado_a is None) == (t.estado == EstadoTicket.ABIERTO)
    primero = resumen()

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s, n_tickets=20)
    assert resumen() == primero
