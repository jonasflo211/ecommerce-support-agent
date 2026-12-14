"""Agent tools: input validated with Pydantic, a description for the model and the function that runs it.

Every tool reuses app/services, so it enforces the same business rules as the API.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema
from sqlalchemy.orm import Session

from app.db.models import Order, OrderStatus, TicketCategory, TicketPriority, TicketStatus
from app.schemas import (
    CommentCreate,
    CommentOut,
    CustomerOut,
    OrderOut,
    RefundCreate,
    RefundOut,
    TicketCreate,
    TicketDetailOut,
    TicketOut,
    TicketUpdate,
)
from app.services import ServiceError, customers, orders, refunds, rules, tickets

AGENT_AUTHOR = "agent"

# The model sends amounts as strings ("150000.00") so they never go through float.
ToolAmount = Annotated[
    Decimal,
    Field(gt=0, max_digits=12, decimal_places=2),
    WithJsonSchema({
        "type": "string",
        "pattern": r"^\d+(\.\d{1,2})?$",
        "description": "Amount in Colombian pesos as a string, with up to 2 decimals. E.g. \"150000.00\"",
    }),
]


class _Input(BaseModel):
    # additionalProperties: false in the schema, so the model can't invent parameters.
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[_Input]
    handler: Callable[[Session, Any], Any]
    # Decides, from the validated input, whether the action needs human confirmation before running.
    requires_confirmation: Callable[[Any], bool] = lambda _input: False
    # False for lookups: they don't change anything in the database.
    modifies: bool = True

    def definition(self) -> dict[str, Any]:
        """Definition in the Claude API tool format (the providers' neutral format)."""
        return {"name": self.name, "description": self.description, "input_schema": _schema(self.input_model)}


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema, self-contained and compact.

    Drops the "title" keys Pydantic adds (they only cost tokens) and replaces every $ref with its
    definition: small local models get references wrong.
    """
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return clean(definitions[node["$ref"].rsplit("/", 1)[-1]])
            return {k: clean(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    return clean(schema)


def _json(schema: type[BaseModel], obj: Any) -> dict[str, Any]:
    return schema.model_validate(obj).model_dump(mode="json")


def _always(_input: Any) -> bool:
    return True


# ---------------------------------------------------------------- lookups


class FindCustomerInput(_Input):
    email: str | None = Field(default=None, description="Customer's exact email")
    name: str | None = Field(default=None, description="Full or partial name; case-insensitive")


def find_customer(db: Session, i: FindCustomerInput) -> list[dict[str, Any]]:
    if not i.email and not i.name:
        raise ServiceError("Provide an email or a name to search for the customer")
    return [_json(CustomerOut, c) for c in customers.find(db, email=i.email, name=i.name, limit=10)]


class GetOrderInput(_Input):
    order_id: int = Field(description="Order ID")


def _order_detail(db: Session, order: Order) -> dict[str, Any]:
    deadline = rules.refund_deadline(order)
    try:
        rules.validate_refundable(order)
        refundable = True
    except ServiceError:
        refundable = False
    return {
        **_json(OrderOut, order),
        "items": [
            {"product_id": i.product_id, "sku": i.product.sku, "product": i.product.name,
             "quantity": i.quantity, "unit_price": str(i.unit_price), "subtotal": str(i.subtotal)}
            for i in order.items
        ],
        "refunds": [_json(RefundOut, r) for r in order.refunds],
        "available_for_refund": str(order.total - refunds.committed(db, order.id)),
        "refundable_until": deadline.isoformat() if deadline and order.status in rules.REFUNDABLE_STATUSES else None,
        # Computed here with the server clock: the model doesn't need to know today's date.
        "refundable_today": refundable,
    }


def get_order(db: Session, i: GetOrderInput) -> dict[str, Any]:
    return _order_detail(db, orders.get(db, i.order_id))


class ListCustomerOrdersInput(_Input):
    customer_id: int = Field(description="Customer ID (look it up first with find_customer if you don't have it)")
    status: OrderStatus | None = Field(default=None, description="Filter by order status")


def list_customer_orders(db: Session, i: ListCustomerOrdersInput) -> list[dict[str, Any]]:
    customers.get(db, i.customer_id)  # clear 404 if the customer doesn't exist
    return [_json(OrderOut, o) for o in orders.find(db, customer_id=i.customer_id, status=i.status, limit=50)]


class GetTicketInput(_Input):
    ticket_id: int = Field(description="Ticket ID")


def get_ticket(db: Session, i: GetTicketInput) -> dict[str, Any]:
    return _json(TicketDetailOut, tickets.get(db, i.ticket_id))


class ListTicketsInput(_Input):
    customer_id: int | None = Field(default=None, description="Only this customer's tickets")
    order_id: int | None = Field(default=None, description="Only this order's tickets")
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: TicketCategory | None = None


def list_tickets(db: Session, i: ListTicketsInput) -> list[dict[str, Any]]:
    return [_json(TicketOut, t) for t in tickets.find(db, **i.model_dump(), limit=50)]


# ---------------------------------------------------------------- tickets


class CreateTicketInput(_Input):
    customer_id: int
    order_id: int | None = Field(default=None, description="Related order, if the case is about an order")
    subject: str = Field(description="One-line summary of the problem")
    description: str = Field(description="Details of the problem in the customer's words")
    category: TicketCategory
    priority: TicketPriority = Field(
        default=TicketPriority.MEDIUM,
        description="high if money is at risk or the customer is left without their product; critical only for fraud or duplicate charges",
    )


def create_ticket(db: Session, i: CreateTicketInput) -> dict[str, Any]:
    return _json(TicketOut, tickets.create(db, TicketCreate(**i.model_dump())))


class UpdateTicketInput(_Input):
    ticket_id: int
    # No "closed": closing has its own tool, which requires confirmation.
    status: Literal["open", "in_progress", "resolved"] | None = None
    priority: TicketPriority | None = None
    assigned_to: str | None = Field(default=None, description="Person or team in charge")


def update_ticket(db: Session, i: UpdateTicketInput) -> dict[str, Any]:
    changes = TicketUpdate(**i.model_dump(exclude={"ticket_id"}, exclude_none=True))
    return _json(TicketOut, tickets.update(db, i.ticket_id, changes))


class AddTicketCommentInput(_Input):
    ticket_id: int
    content: str = Field(description="Internal note: what was checked, what was done or what is still pending")


def add_ticket_comment(db: Session, i: AddTicketCommentInput) -> dict[str, Any]:
    comment = tickets.add_comment(db, i.ticket_id, CommentCreate(author=AGENT_AUTHOR, content=i.content))
    return _json(CommentOut, comment)


class CloseTicketInput(_Input):
    ticket_id: int
    resolution: str = Field(description="How the case was resolved; stored as the ticket's last comment")


def close_ticket(db: Session, i: CloseTicketInput) -> dict[str, Any]:
    # Validate before commenting, so a ticket that won't close doesn't get a closing comment.
    ticket = tickets.get(db, i.ticket_id)
    rules.validate_ticket_closure(ticket.id, refunds.pending_for_ticket(db, ticket.id))
    tickets.add_comment(db, i.ticket_id, CommentCreate(author=AGENT_AUTHOR, content=f"Closed: {i.resolution}"))
    return _json(TicketOut, tickets.update(db, i.ticket_id, TicketUpdate(status=TicketStatus.CLOSED)))


# ---------------------------------------------------------------- orders and refunds


class CancelOrderInput(_Input):
    order_id: int
    reason: str = Field(description="Why it is being cancelled, according to the customer")


def cancel_order(db: Session, i: CancelOrderInput) -> dict[str, Any]:
    return _order_detail(db, orders.cancel(db, i.order_id))


class RequestRefundInput(_Input):
    order_id: int
    amount: ToolAmount
    reason: str
    ticket_id: int | None = Field(default=None, description="Ticket for the case; recommended for traceability")


def request_refund(db: Session, i: RequestRefundInput) -> dict[str, Any]:
    return _json(RefundOut, refunds.create(db, RefundCreate(**i.model_dump())))


class ResolveRefundInput(_Input):
    refund_id: int


def approve_refund(db: Session, i: ResolveRefundInput) -> dict[str, Any]:
    return _json(RefundOut, refunds.approve(db, i.refund_id))


class RejectRefundInput(_Input):
    refund_id: int
    reason: str = Field(description="Why it is rejected; recorded on the refund's ticket if it has one")


def reject_refund(db: Session, i: RejectRefundInput) -> dict[str, Any]:
    refund = refunds.reject(db, i.refund_id)
    if refund.ticket_id is not None:
        tickets.add_comment(db, refund.ticket_id, CommentCreate(
            author=AGENT_AUTHOR, content=f"Refund {refund.id} rejected: {i.reason}"))
    return _json(RefundOut, refund)


# ---------------------------------------------------------------- registry

TOOLS: list[Tool] = [
    Tool(
        "find_customer",
        "Search customers by exact email or partial name. Use it first whenever the operator mentions a "
        "customer by name or email and you need their ID for any other tool. Returns up to 10 matches; if "
        "there are several, ask which one before acting.",
        FindCustomerInput, find_customer, modifies=False,
    ),
    Tool(
        "get_order",
        "Return an order's details: status, dates, tracking number, products, existing refunds, amount still "
        "available to refund, refund deadline and whether it can still be refunded today. Use it before "
        "cancelling or refunding an order, and whenever the operator asks about an order's status or contents.",
        GetOrderInput, get_order, modifies=False,
    ),
    Tool(
        "list_customer_orders",
        "List a customer's orders, optionally filtered by status. Use it when the operator talks about "
        "'their order' or 'the last order' without giving the number.",
        ListCustomerOrdersInput, list_customer_orders, modifies=False,
    ),
    Tool(
        "get_ticket",
        "Return a ticket with all its comments. Use it before updating or closing a ticket to know its history.",
        GetTicketInput, get_ticket, modifies=False,
    ),
    Tool(
        "list_tickets",
        "List tickets filtered by customer, order, status, priority or category. Use it to check whether a "
        "ticket for the case already exists before creating one, or when asked for a summary of open or urgent tickets.",
        ListTicketsInput, list_tickets, modifies=False,
    ),
    Tool(
        "create_ticket",
        "Open a support ticket for a customer. Use it when the customer reports a new problem and there is no "
        "open ticket for the same case yet (check with list_tickets).",
        CreateTicketInput, create_ticket,
    ),
    Tool(
        "update_ticket",
        "Change a ticket's status (open, in_progress, resolved), priority or assignee. "
        "It cannot close tickets: use close_ticket for that.",
        UpdateTicketInput, update_ticket,
    ),
    Tool(
        "add_ticket_comment",
        "Add an internal note to a ticket. Use it to record what you checked or did on the case.",
        AddTicketCommentInput, add_ticket_comment,
    ),
    Tool(
        "close_ticket",
        "Close a ticket, recording the resolution as a comment. Requires human confirmation. Fails if the "
        "ticket has refunds that were neither approved nor rejected.",
        CloseTicketInput, close_ticket, _always,
    ),
    Tool(
        "cancel_order",
        "Cancel an order and return its products to stock. Requires human confirmation. Only works for orders "
        "that are pending payment or paid; a shipped order can't be cancelled (offer a refund after delivery).",
        CancelOrderInput, cancel_order, _always,
    ),
    Tool(
        "request_refund",
        "Record a refund request for an order delivered 30 days ago or less, for an amount that doesn't exceed "
        "what is available (check it with get_order). It stays requested until approved. "
        f"Amounts above {rules.REFUND_CONFIRMATION_THRESHOLD} require human confirmation.",
        RequestRefundInput, request_refund,
        lambda i: rules.refund_requires_confirmation(i.amount),
    ),
    Tool(
        "approve_refund",
        "Approve a requested refund; the money goes back to the customer. Requires human confirmation.",
        ResolveRefundInput, approve_refund, _always,
    ),
    Tool(
        "reject_refund",
        "Reject a requested refund and record the reason on its ticket. Requires human confirmation.",
        RejectRefundInput, reject_refund, _always,
    ),
]

TOOLS_BY_NAME: dict[str, Tool] = {t.name: t for t in TOOLS}


def definitions() -> list[dict[str, Any]]:
    """Tool list to send to the model. Fixed order: it helps prompt caching."""
    return [t.definition() for t in TOOLS]
