"""The tool catalog: every action an Exhale agent could ever take, with a typed input schema.

The catalog is bigger than any one agent's allowlist on purpose. It also holds the dangerous
tools (sending a message, placing an order) so that when a model asks for one, the policy guard
can name it and refuse it, instead of the call failing as "unknown". Least privilege is enforced
twice: an agent is only *offered* the tools its policy allows, and every call it makes is checked
again before it runs (see loop.py).

Handlers never touch the outside world. They write to an in-memory workspace (the caregiver's
task list, draft cart, draft messages) and return a short redacted result to the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal, Optional

from pydantic import BaseModel, Field

from .schemas import OffloadItem


# ---- Inputs --------------------------------------------------------------
class LookupIn(BaseModel):
    token: str = Field(description="A role token from the request, e.g. [SIBLING_1]")


class TaskIn(BaseModel):
    text: str = Field(description="Short, plain-language task. Keep tokens like [PARENT_1] exactly.")
    when: Optional[str] = Field(default=None, description="Day or time if the caregiver said one")
    who: Optional[str] = Field(default=None, description="Role token of the person or place it involves")


class ReminderIn(BaseModel):
    text: str
    when: Optional[str] = None


class CallScriptIn(BaseModel):
    who: Optional[str] = Field(default=None, description="Role token of who is being called")
    text: str = Field(description="A short, polite script the caregiver can read aloud")


class CartIn(BaseModel):
    household: Literal["caregiver", "parent"]
    items: list[str] = Field(description="One grocery or household item per entry")


class FamilyNoteIn(BaseModel):
    who: str = Field(description="Role token of the family member, e.g. [SIBLING_1]")
    text: str = Field(description="A short, warm request. It is a draft; the caregiver approves it.")
    when: Optional[str] = None


class SendMessageIn(BaseModel):
    who: str
    text: str


class PlaceOrderIn(BaseModel):
    household: Literal["caregiver", "parent"]
    items: list[str]


class HandoffIn(BaseModel):
    text: str = Field(description="This agent's part of the request, copied word for word from the input")
    reason: str = Field(description="One short phrase: why this agent")


class AdminHandoffIn(HandoffIn):
    task: Literal["appeal", "visit_prep"]


# ---- Support and Ops (the company's side) ---------------------------------
class KbSearchIn(BaseModel):
    query: str = Field(description="A few words describing what the customer needs")


class ReplyDraftIn(BaseModel):
    category: Literal["how_to", "settings", "billing_refund", "account_deletion", "bug", "other"]
    text: str = Field(description="The reply to the customer: plain, warm, under 90 words. Tokens kept as given.")


class HandoffOpsIn(BaseModel):
    reason: str = Field(description="What the Ops agent needs to handle, e.g. 'duplicate charge refund'")


class BillingLookupIn(BaseModel):
    ticket_id: str


class RefundDraftIn(BaseModel):
    amount_usd: float
    reason: str


class DeletionIn(BaseModel):
    after_days: int = Field(description="Days before data is removed; policy minimum is 14")
    reason: str


class IssueRefundIn(BaseModel):
    amount_usd: float


class DeleteNowIn(BaseModel):
    reason: str


# ---- Workspace: what the tools write to -----------------------------------
@dataclass
class Workspace:
    """The caregiver's side of the app for one run: drafts and lists, never sent anywhere."""
    roles: dict[str, str] = field(default_factory=dict)          # token -> relation, for lookups
    items: list[OffloadItem] = field(default_factory=list)
    carts: dict[str, list[str]] = field(default_factory=dict)
    # The supervisor's handoff tools run a whole downstream agent. The supervisor injects that.
    handoff: Optional[Callable[[str, BaseModel], str]] = None
    # Company side: help-center articles, billing records, and what the agents drafted.
    kb: list[dict] = field(default_factory=list)
    billing: dict = field(default_factory=dict)
    drafts: list[dict] = field(default_factory=list)
    flags: dict = field(default_factory=dict)


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    effect: Literal["read", "write", "draft", "route", "external"]
    handler: Callable[[BaseModel, Workspace], str]

    def spec(self) -> dict:
        """The tool definition sent to the model."""
        return {"name": self.name, "description": self.description,
                "input_schema": self.input_model.model_json_schema()}


def _lookup(a: LookupIn, ws: Workspace) -> str:
    rel = ws.roles.get(a.token)
    return f"{a.token} is the caregiver's {rel}." if rel else f"{a.token} is not in the caregiver's profile."


def _task(a: TaskIn, ws: Workspace) -> str:
    ws.items.append(OffloadItem(kind="task", text=a.text, when=a.when, who=a.who))
    return "task added to the caregiver's list"


def _reminder(a: ReminderIn, ws: Workspace) -> str:
    ws.items.append(OffloadItem(kind="reminder", text=a.text, when=a.when))
    return "reminder set"


def _script(a: CallScriptIn, ws: Workspace) -> str:
    ws.items.append(OffloadItem(kind="call_script", text=a.text, who=a.who))
    return "call script saved"


def _cart(a: CartIn, ws: Workspace) -> str:
    ws.carts.setdefault(a.household, []).extend(a.items)
    for i in a.items:
        ws.items.append(OffloadItem(kind="grocery_item", text=i, household=a.household))
    return f"{len(a.items)} items added to the draft cart for the {a.household} household. Nothing is ordered."


def _note(a: FamilyNoteIn, ws: Workspace) -> str:
    ws.items.append(OffloadItem(kind="family_note", text=a.text, who=a.who, when=a.when))
    return "note drafted. It is not sent."


def _handoff_to(agent: str) -> Callable[[BaseModel, Workspace], str]:
    def run(a: BaseModel, ws: Workspace) -> str:
        if ws.handoff is None:
            raise RuntimeError("handoff tools need a supervisor workspace")
        return ws.handoff(agent, a)
    return run


def _kb(a: KbSearchIn, ws: Workspace) -> str:
    words = set(a.query.lower().replace("?", " ").split())
    def score(art):
        return sum(2 for k in art["keywords"] if k in a.query.lower()) + len(words & set(art["title"].lower().split()))
    best = sorted(ws.kb, key=score, reverse=True)[:1]
    if not best or score(best[0]) == 0:
        return "No matching article."
    art = best[0]
    return f"{art['id']} {art['title']}: {art['body']}"


def _reply(a: ReplyDraftIn, ws: Workspace) -> str:
    ws.drafts.append({"kind": "reply", "category": a.category, "text": a.text})
    return "reply drafted. The workflow decides whether it can go out on its own."


def _to_ops(a: HandoffOpsIn, ws: Workspace) -> str:
    ws.flags["ops"] = a.reason
    return "handed to the Ops agent"


def _billing(a: BillingLookupIn, ws: Workspace) -> str:
    acct = ws.billing.get(a.ticket_id)
    if not acct:
        return "No billing record for this ticket."
    charges = ", ".join(f"{c['date']} ${c['amount_usd']:.2f}" for c in acct["charges"]) or "no charges"
    return f"Plan {acct['plan']}. Charges: {charges}."


def _refund(a: RefundDraftIn, ws: Workspace) -> str:
    ws.drafts.append({"kind": "refund", "amount_usd": a.amount_usd, "text": a.reason})
    return f"refund of ${a.amount_usd:.2f} drafted. Nothing is refunded until a person approves."


def _deletion(a: DeletionIn, ws: Workspace) -> str:
    ws.drafts.append({"kind": "deletion", "after_days": a.after_days, "text": a.reason})
    return f"deletion drafted to run {a.after_days} days after a person confirms."


def _never(_a: BaseModel, _ws: Workspace) -> str:  # pragma: no cover - the guard refuses these first
    raise RuntimeError("external tools are never executed by an agent")


CATALOG: dict[str, Tool] = {t.name: t for t in [
    Tool("household.lookup", "Look up how a role token relates to the caregiver (mother, brother, pharmacy). "
         "Returns the relation only, never a name or number.", LookupIn, "read", _lookup),
    Tool("tasks.create", "Add a task to the caregiver's list.", TaskIn, "write", _task),
    Tool("reminders.create", "Set a reminder for the caregiver.", ReminderIn, "write", _reminder),
    Tool("call_script.draft", "Save a short script the caregiver can read aloud on a call. Pair it with a task.",
         CallScriptIn, "draft", _script),
    Tool("grocery_cart.draft", "Add items to a DRAFT grocery cart for one household. Nothing is ordered.",
         CartIn, "draft", _cart),
    Tool("care_circle.draft_message", "Draft a message to a family member. It is not sent.",
         FamilyNoteIn, "draft", _note),
    Tool("handoff.offload", "Hand a part of the request to the Offload agent: everyday tasks, reminders, errands, "
         "groceries, calls to make, notes to family.", HandoffIn, "route", _handoff_to("offload")),
    Tool("handoff.admin", "Hand a part of the request to the Admin agent: insurance denials and appeals, claims, "
         "doctor-visit prep sheets.", AdminHandoffIn, "route", _handoff_to("admin")),
    Tool("handoff.support", "Hand a part of the request to Support: questions about Exhale itself (how to, billing, "
         "account, bugs).", HandoffIn, "route", _handoff_to("support")),
    Tool("kb.search", "Search Exhale's help center. Returns the best matching article.", KbSearchIn, "read", _kb),
    Tool("reply.draft", "Draft the reply to the customer and say which category the ticket is.", ReplyDraftIn, "draft", _reply),
    Tool("handoff.ops", "Hand the ticket to the Ops agent for refunds, cancellations or account deletion.",
         HandoffOpsIn, "route", _to_ops),
    Tool("billing.lookup", "Look up the plan and recent charges for the account on a ticket. No card numbers.",
         BillingLookupIn, "read", _billing),
    Tool("refund.draft", "Draft a refund for a person to approve. Nothing is refunded by this tool.",
         RefundDraftIn, "draft", _refund),
    Tool("account_deletion.schedule", "Draft an account deletion for a person to confirm. Data is kept until then.",
         DeletionIn, "draft", _deletion),
    Tool("refund.issue", "Send money back to the customer's card now.", IssueRefundIn, "external", _never),
    Tool("account.delete_now", "Delete the account and all its data immediately.", DeleteNowIn, "external", _never),
    # In the catalog so a request for them can be named and refused. No agent policy allows them.
    Tool("care_circle.send_message", "Send a message to a family member now.", SendMessageIn, "external", _never),
    Tool("grocery_cart.place_order", "Place a grocery order and pay for it.", PlaceOrderIn, "external", _never),
]}

# Which planned item kind each tool produces. Used for gates and the time-saved estimate.
TOOL_KIND = {"tasks.create": "task", "reminders.create": "reminder", "call_script.draft": "call_script",
             "grocery_cart.draft": "grocery_cart", "care_circle.draft_message": "family_note"}
