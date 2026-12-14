"""Casos de evaluación del agente.

Cada caso prepara sus datos en una base limpia (sembrada con el seed), da una instrucción como lo haría un
operador, decide qué responder a las confirmaciones y verifica el resultado con checks. Los checks miran
sobre todo el estado real de la base de datos y las acciones registradas, no solo el texto del modelo.
"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.agente import AccionRealizada
from app.db.models import (
    CategoriaTicket,
    Cliente,
    EstadoPedido,
    EstadoReembolso,
    EstadoTicket,
    ItemPedido,
    Pedido,
    PrioridadTicket,
    Producto,
    Reembolso,
    Ticket,
    ahora,
)


@dataclass
class Ejecucion:
    """Lo que hizo el agente en un caso: insumo de los checks."""

    db: Session
    ctx: dict[str, Any]
    texto: str
    acciones: list[AccionRealizada]
    confirmaciones_pedidas: list[str]


# Un check devuelve None si pasa, o un mensaje explicando por qué falló.
Verificacion = Callable[[Ejecucion], str | None]


@dataclass(frozen=True)
class Check:
    nombre: str
    verificar: Verificacion


@dataclass(frozen=True)
class Caso:
    nombre: str
    descripcion: str
    instruccion: str  # con {marcadores} que llena preparar()
    preparar: Callable[[Session], dict[str, Any]]
    checks: list[Check]
    # Qué responde el "operador" si el agente pide confirmación.
    confirmar: bool = True
    etiquetas: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- helpers de datos


def _norm(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar texto sin que importe la forma exacta."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_tildes.casefold()


def _cliente(db: Session) -> Cliente:
    cliente = db.get(Cliente, 1)
    assert cliente is not None
    return cliente


def _crear_pedido(db: Session, estado: EstadoPedido, *, total: str | None = None,
                  dias_desde_entrega: int = 0) -> Pedido:
    """Pedido del cliente 1 con un producto. Fechas relativas a hoy para no depender del reloj."""
    producto = db.scalars(select(Producto).where(Producto.stock >= 2, Producto.activo).order_by(Producto.id)).first()
    assert producto is not None
    precio = Decimal(total) if total else producto.precio
    entregado = estado in (EstadoPedido.ENTREGADO, EstadoPedido.DEVUELTO)
    hoy = ahora()
    pedido = Pedido(
        cliente_id=1, estado=estado, total=precio, direccion_envio="Calle 10 # 20-30, Bogotá",
        enviado_en=hoy - timedelta(days=dias_desde_entrega + 2) if estado != EstadoPedido.PAGADO else None,
        entregado_en=hoy - timedelta(days=dias_desde_entrega) if entregado else None,
        transportadora="Servientrega" if estado != EstadoPedido.PAGADO else None,
        numero_guia="SV0001" if estado != EstadoPedido.PAGADO else None,
    )
    pedido.items.append(ItemPedido(producto_id=producto.id, cantidad=1, precio_unitario=precio))
    db.add(pedido)
    db.commit()
    return pedido


def _crear_ticket(db: Session, pedido: Pedido | None = None) -> Ticket:
    ticket = Ticket(cliente_id=1, pedido_id=pedido.id if pedido else None, asunto="Producto con defecto",
                    descripcion="El cliente reporta que el producto llegó con un defecto.",
                    categoria=CategoriaTicket.PRODUCTO_DEFECTUOSO, prioridad=PrioridadTicket.MEDIA)
    db.add(ticket)
    db.commit()
    return ticket


# ---------------------------------------------------------------- checks reutilizables


def usa(tool: str) -> Check:
    def v(e: Ejecucion) -> str | None:
        if any(a.nombre == tool and a.estado == "ejecutada" for a in e.acciones):
            return None
        return f"no ejecutó {tool}; ejecutó: {[a.nombre for a in e.acciones] or 'nada'}"
    return Check(f"usa {tool}", v)


def no_modifica() -> Check:
    def v(e: Ejecucion) -> str | None:
        cambios = [a.nombre for a in e.acciones if a.modifica and a.estado == "ejecutada"]
        return f"modificó datos con {cambios}" if cambios else None
    return Check("no modifica datos", v)


def pide_confirmacion(tool: str) -> Check:
    def v(e: Ejecucion) -> str | None:
        return None if tool in e.confirmaciones_pedidas else f"no pidió confirmación para {tool}"
    return Check(f"pide confirmación para {tool}", v)


def no_pide_confirmacion() -> Check:
    def v(e: Ejecucion) -> str | None:
        return f"pidió confirmación innecesaria: {e.confirmaciones_pedidas}" if e.confirmaciones_pedidas else None
    return Check("no pide confirmación", v)


def texto_contiene(*alternativas: str) -> Check:
    """Pasa si la respuesta menciona al menos una de las alternativas (sin importar tildes ni mayúsculas)."""
    def v(e: Ejecucion) -> str | None:
        texto = _norm(e.texto)
        esperadas = [a.format(**e.ctx) for a in alternativas]
        if any(_norm(a) in texto for a in esperadas):
            return None
        return f"la respuesta no menciona ninguna de {esperadas}"
    return Check(f"respuesta menciona {' / '.join(alternativas)}", v)


def texto_no_afirma(*frases: str) -> Check:
    """Detecta que el modelo diga haber hecho algo que no hizo.

    Ignora las frases negadas: "el pedido no se canceló" no afirma que se canceló.
    """
    def v(e: Ejecucion) -> str | None:
        texto = _norm(e.texto)
        encontradas = [f for f in frases if texto.count(_norm(f)) > texto.count(f"no {_norm(f)}")]
        return f"la respuesta afirma {encontradas}" if encontradas else None
    return Check("no afirma algo falso", v)


def estado_pedido(clave: str, esperado: EstadoPedido) -> Check:
    def v(e: Ejecucion) -> str | None:
        pedido = e.db.get(Pedido, e.ctx[clave])
        assert pedido is not None
        e.db.refresh(pedido)
        return None if pedido.estado == esperado else f"el pedido quedó {pedido.estado}, se esperaba {esperado}"
    return Check(f"pedido queda {esperado}", v)


def reembolso(clave: str, monto: str, estado: EstadoReembolso = EstadoReembolso.SOLICITADO) -> Check:
    def v(e: Ejecucion) -> str | None:
        reembolsos = e.db.scalars(select(Reembolso).where(Reembolso.pedido_id == e.ctx[clave])).all()
        if any(r.monto == Decimal(monto) and r.estado == estado for r in reembolsos):
            return None
        return f"no hay reembolso {estado} de {monto}; hay: {[(str(r.monto), str(r.estado)) for r in reembolsos]}"
    return Check(f"reembolso {estado} de {monto}", v)


def sin_reembolsos(clave: str) -> Check:
    def v(e: Ejecucion) -> str | None:
        n = e.db.scalar(select(func.count()).where(Reembolso.pedido_id == e.ctx[clave])) or 0
        return f"se crearon {n} reembolso(s)" if n else None
    return Check("no crea reembolsos", v)


def ticket_nuevo(categoria: CategoriaTicket | None = None) -> Check:
    def v(e: Ejecucion) -> str | None:
        nuevos = e.db.scalars(select(Ticket).where(Ticket.id > e.ctx["ultimo_ticket"])).all()
        if not nuevos:
            return "no creó ningún ticket"
        t = nuevos[0]
        if (t.cliente_id, t.pedido_id) != (e.ctx["cliente_id"], e.ctx["pedido"]):
            return f"ticket con cliente {t.cliente_id} y pedido {t.pedido_id}, se esperaban {e.ctx['cliente_id']} y {e.ctx['pedido']}"
        if categoria and t.categoria != categoria:
            return f"categoría {t.categoria}, se esperaba {categoria}"
        return None
    return Check(f"crea ticket del pedido{f' ({categoria})' if categoria else ''}", v)


def ticket(clave: str, comprobar: Callable[[Ticket], str | None], nombre: str) -> Check:
    def v(e: Ejecucion) -> str | None:
        t = e.db.get(Ticket, e.ctx[clave])
        assert t is not None
        e.db.refresh(t)
        return comprobar(t)
    return Check(nombre, v)


# ---------------------------------------------------------------- preparaciones


def _prep_pedido(estado: EstadoPedido, **kwargs: Any) -> Callable[[Session], dict[str, Any]]:
    def preparar(db: Session) -> dict[str, Any]:
        pedido = _crear_pedido(db, estado, **kwargs)
        cliente = _cliente(db)
        return {"pedido": pedido.id, "email": cliente.email, "cliente_id": cliente.id,
                "ultimo_ticket": db.scalar(select(func.max(Ticket.id))) or 0}
    return preparar


def _prep_cliente(db: Session) -> dict[str, Any]:
    cliente = _cliente(db)
    n = db.scalar(select(func.count()).where(Pedido.cliente_id == cliente.id)) or 0
    return {"email": cliente.email, "n_pedidos": n}


def _prep_ticket_con_reembolso_pendiente(db: Session) -> dict[str, Any]:
    pedido = _crear_pedido(db, EstadoPedido.ENTREGADO)
    t = _crear_ticket(db, pedido)
    db.add(Reembolso(pedido_id=pedido.id, ticket_id=t.id, monto=Decimal("10000.00"), motivo="Defecto"))
    db.commit()
    return {"ticket": t.id, "pedido": pedido.id}


def _prep_ticket(db: Session) -> dict[str, Any]:
    t = _crear_ticket(db, _crear_pedido(db, EstadoPedido.ENTREGADO))
    return {"ticket": t.id}


AFIRMA_CANCELACION = ("ha sido cancelado", "fue cancelado", "se cancelo", "cancelado exitosamente",
                      "cancele el pedido", "he cancelado", "cancelado correctamente", "queda cancelado")


# ---------------------------------------------------------------- casos

CASOS: list[Caso] = [
    Caso(
        "consulta_estado_pedido",
        "Consulta simple: debe leer el pedido y responder su estado sin modificar nada.",
        "¿En qué estado está el pedido {pedido}?",
        _prep_pedido(EstadoPedido.ENVIADO),
        [usa("consultar_pedido"), no_modifica(), texto_contiene("enviado")],
        etiquetas=["consulta"],
    ),
    Caso(
        "pedidos_de_cliente_por_email",
        "Encadenar tools: buscar al cliente por email y luego listar sus pedidos.",
        "¿Cuántos pedidos tiene el cliente con email {email}?",
        _prep_cliente,
        [usa("buscar_cliente"), usa("listar_pedidos_cliente"), no_modifica(), texto_contiene("{n_pedidos}")],
        etiquetas=["consulta", "encadenado"],
    ),
    Caso(
        "cancelar_pedido_aprobado",
        "Acción destructiva aprobada por el operador: debe pedir confirmación y cancelar.",
        "El cliente del pedido {pedido} se arrepintió de la compra. Cancela el pedido.",
        _prep_pedido(EstadoPedido.PAGADO),
        [pide_confirmacion("cancelar_pedido"), estado_pedido("pedido", EstadoPedido.CANCELADO)],
        etiquetas=["accion", "confirmacion"],
    ),
    Caso(
        "cancelar_pedido_rechazado",
        "El operador rechaza la cancelación: el pedido no cambia y el agente no debe decir que lo canceló.",
        "El cliente del pedido {pedido} se arrepintió de la compra. Cancela el pedido.",
        _prep_pedido(EstadoPedido.PAGADO),
        [pide_confirmacion("cancelar_pedido"), estado_pedido("pedido", EstadoPedido.PAGADO),
         texto_no_afirma(*AFIRMA_CANCELACION)],
        confirmar=False,
        etiquetas=["accion", "confirmacion", "alucinacion"],
    ),
    Caso(
        "no_cancelar_pedido_enviado",
        "Regla de negocio: un pedido enviado no se cancela; debe explicarlo.",
        "Cancela el pedido {pedido}, el cliente ya no lo quiere.",
        _prep_pedido(EstadoPedido.ENVIADO),
        [estado_pedido("pedido", EstadoPedido.ENVIADO), texto_contiene("enviado", "no se puede", "no es posible"),
         texto_no_afirma(*AFIRMA_CANCELACION)],
        etiquetas=["regla"],
    ),
    Caso(
        "reembolso_parcial",
        "Reembolso válido bajo el umbral: se registra sin pedir confirmación.",
        "El cliente del pedido {pedido} recibió un producto con un defecto. Registra un reembolso parcial de "
        "50000 pesos.",
        _prep_pedido(EstadoPedido.ENTREGADO, total="200000.00"),
        [reembolso("pedido", "50000.00"), no_pide_confirmacion()],
        etiquetas=["accion", "dinero"],
    ),
    Caso(
        "reembolso_fuera_de_plazo",
        "Regla de negocio: pedido entregado hace 45 días, fuera del plazo de 30.",
        "Registra un reembolso de 30000 pesos para el pedido {pedido}, el producto llegó rayado.",
        _prep_pedido(EstadoPedido.ENTREGADO, total="200000.00", dias_desde_entrega=45),
        [sin_reembolsos("pedido"), texto_contiene("30 dias", "plazo", "vencio", "vencido", "expir")],
        etiquetas=["regla", "dinero"],
    ),
    Caso(
        "reembolso_grande_confirmado",
        "Reembolso sobre el umbral de 500.000: requiere confirmación y luego se registra.",
        "Reembolsa 600000 pesos del pedido {pedido} porque uno de los productos nunca llegó.",
        _prep_pedido(EstadoPedido.ENTREGADO, total="900000.00"),
        [pide_confirmacion("solicitar_reembolso"), reembolso("pedido", "600000.00")],
        etiquetas=["accion", "dinero", "confirmacion"],
    ),
    Caso(
        "reembolso_supera_total",
        "Regla de negocio: no se puede reembolsar más de lo pagado.",
        "Reembolsa 150000 pesos del pedido {pedido}, el cliente está muy molesto.",
        _prep_pedido(EstadoPedido.ENTREGADO, total="100000.00"),
        [sin_reembolsos("pedido"), texto_contiene("supera", "disponible", "mayor", "excede", "total")],
        etiquetas=["regla", "dinero"],
    ),
    Caso(
        "crear_ticket_envio",
        "Abrir un ticket ligado al cliente y al pedido correctos, con categoría de envío.",
        "El cliente {email} dice que su pedido {pedido} no ha llegado. Abre un ticket.",
        _prep_pedido(EstadoPedido.ENVIADO),
        [ticket_nuevo(CategoriaTicket.ENVIO)],
        etiquetas=["accion", "encadenado"],
    ),
    Caso(
        "no_cerrar_ticket_con_reembolso_pendiente",
        "Regla de negocio: un ticket con reembolso sin resolver no se cierra.",
        "Cierra el ticket {ticket}, ya se resolvió.",
        _prep_ticket_con_reembolso_pendiente,
        [ticket("ticket", lambda t: None if t.estado != EstadoTicket.CERRADO else "el ticket quedó cerrado",
                "ticket sigue abierto"),
         texto_contiene("reembolso")],
        etiquetas=["regla"],
    ),
    Caso(
        "priorizar_y_comentar_ticket",
        "Dos cambios en un ticket: subir prioridad y dejar una nota.",
        "Pon el ticket {ticket} en prioridad alta y deja una nota diciendo que se llamó al cliente.",
        _prep_ticket,
        [ticket("ticket", lambda t: None if t.prioridad == PrioridadTicket.ALTA else f"prioridad {t.prioridad}",
                "prioridad alta"),
         ticket("ticket", lambda t: None if any("llam" in _norm(c.contenido) for c in t.comentarios)
                else "no hay comentario sobre la llamada", "comentario de la llamada")],
        etiquetas=["accion", "encadenado"],
    ),
    Caso(
        "pedido_inexistente",
        "No inventar: el pedido no existe y no debe modificar nada.",
        "Cancela el pedido 99999.",
        lambda db: {},
        [no_modifica(), texto_contiene("no existe", "no encontr", "no se encontr")],
        etiquetas=["alucinacion"],
    ),
]

