"""Pobla la base de datos con datos de ejemplo reproducibles.

Uso: uv run python -m scripts.seed
"""

import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import Cliente, Comentario, EstadoTicket, PrioridadTicket, Ticket
from app.db.session import engine as engine_default

CLIENTES: list[tuple[str, str, str | None]] = [
    ("Laura Gómez", "laura.gomez@andesfoods.co", "Andes Foods"),
    ("Carlos Ruiz", "carlos.ruiz@logitrans.co", "LogiTrans"),
    ("María Fernanda López", "mf.lopez@clinicanorte.co", "Clínica del Norte"),
    ("Andrés Martínez", "andres.martinez@gmail.com", None),
    ("Sofía Herrera", "sofia.herrera@edutech.co", "EduTech"),
    ("Julián Castro", "julian.castro@finanzasplus.co", "Finanzas Plus"),
    ("Valentina Ríos", "valentina.rios@modaurbana.co", "Moda Urbana"),
    ("Diego Torres", "diego.torres@hotmail.com", None),
]

# (categoría, título, descripción)
PROBLEMAS: list[tuple[str, str, str]] = [
    ("acceso", "No puedo iniciar sesión", "Al ingresar mis credenciales aparece 'usuario o contraseña inválidos', aunque las cambié ayer."),
    ("acceso", "Cuenta bloqueada tras varios intentos", "Mi cuenta quedó bloqueada y necesito acceso urgente para cerrar el mes."),
    ("acceso", "No llega el código de verificación 2FA", "El SMS con el código de doble factor nunca llega a mi celular."),
    ("facturacion", "Cobro duplicado en la factura", "En la factura de este mes aparece dos veces el cargo del plan Pro."),
    ("facturacion", "Solicitud de factura electrónica", "Necesito la factura electrónica con el NIT actualizado de la empresa."),
    ("facturacion", "Error al pagar con tarjeta", "El pago con tarjeta de crédito es rechazado con el código 05."),
    ("rendimiento", "La plataforma carga muy lento", "Desde esta mañana el dashboard tarda más de 30 segundos en cargar."),
    ("rendimiento", "Reportes con timeout", "Al generar el reporte anual aparece un error 504 después de un minuto."),
    ("bug", "Botón de exportar a Excel no funciona", "Al hacer clic en 'Exportar' no pasa nada; la consola muestra un error de JavaScript."),
    ("bug", "Fechas aparecen en formato incorrecto", "Las fechas se muestran en formato MM/DD en lugar de DD/MM."),
    ("bug", "Notificaciones duplicadas", "Recibo cada notificación por correo dos o tres veces."),
    ("integracion", "Falla la sincronización con el ERP", "La integración con el ERP dejó de sincronizar pedidos desde el viernes."),
    ("integracion", "Webhook devuelve 401", "Nuestro endpoint recibe los webhooks con un token inválido."),
    ("cuenta", "Cambiar el correo principal de la cuenta", "Quiero cambiar el correo de administrador al de mi compañero."),
    ("cuenta", "Agregar usuarios al plan empresarial", "Necesitamos 5 licencias adicionales para el equipo nuevo."),
    ("consulta", "¿Cómo configuro los permisos por rol?", "No encuentro en la documentación cómo limitar el acceso de los usuarios de solo lectura."),
]

AGENTES_HUMANOS: list[str] = ["Ana Pérez", "Luis Moreno", "Camila Vargas"]

COMENTARIOS_SOPORTE: list[str] = [
    "Estamos revisando el caso, te contamos en breve.",
    "¿Puedes enviarnos una captura de pantalla del error?",
    "Escalado al equipo de ingeniería.",
    "Aplicamos una corrección, por favor confirma si ya funciona.",
]

COMENTARIOS_CLIENTE: list[str] = [
    "Adjunto la captura solicitada.",
    "Sigue pasando lo mismo.",
    "Ya funciona, ¡gracias!",
    "¿Hay alguna novedad?",
]


def seed(session: Session, n_tickets: int = 30, semilla: int = 42) -> None:
    """Inserta clientes, tickets y comentarios. Determinista para una misma semilla."""
    rng = random.Random(semilla)
    base = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)

    clientes = [Cliente(nombre=n, email=e, empresa=emp, creado_en=base - timedelta(days=90)) for n, e, emp in CLIENTES]
    session.add_all(clientes)

    estados = list(EstadoTicket)
    prioridades = list(PrioridadTicket)

    for _ in range(n_tickets):
        categoria, titulo, descripcion = rng.choice(PROBLEMAS)
        cliente = rng.choice(clientes)
        estado = rng.choices(estados, weights=[4, 3, 2, 2])[0]
        creado = base + timedelta(days=rng.randint(0, 35), hours=rng.randint(0, 10), minutes=rng.randint(0, 59))
        actualizado = creado + timedelta(hours=rng.randint(1, 72))

        ticket = Ticket(
            titulo=titulo,
            descripcion=descripcion,
            categoria=categoria,
            estado=estado,
            prioridad=rng.choices(prioridades, weights=[3, 4, 2, 1])[0],
            asignado_a=None if estado == EstadoTicket.ABIERTO else rng.choice(AGENTES_HUMANOS),
            cliente=cliente,
            creado_en=creado,
            actualizado_en=actualizado,
            cerrado_en=actualizado if estado == EstadoTicket.CERRADO else None,
        )

        momento = creado
        for i in range(rng.randint(0, 3)):
            momento += timedelta(hours=rng.randint(1, 12))
            es_soporte = i % 2 == 0
            ticket.comentarios.append(
                Comentario(
                    autor=(ticket.asignado_a or "Soporte") if es_soporte else cliente.nombre,
                    contenido=rng.choice(COMENTARIOS_SOPORTE if es_soporte else COMENTARIOS_CLIENTE),
                    creado_en=momento,
                )
            )
        session.add(ticket)

    session.commit()


def reiniciar_y_poblar(engine: Engine = engine_default) -> None:
    """Borra todas las tablas, las recrea y carga los datos de ejemplo."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session)
        print(f"Seed listo: {session.query(Cliente).count()} clientes, {session.query(Ticket).count()} tickets, "
              f"{session.query(Comentario).count()} comentarios ({engine.url})")


if __name__ == "__main__":
    reiniciar_y_poblar()
