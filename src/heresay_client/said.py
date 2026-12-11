"""``POST /lookup/said`` (contract 1.42, experimental): who said a proposition, or what was read from a told event,
grouped by claimant (`api-contract.md`; Heresay's `docs/decisions/claims-flow.md`, 3).

A page lists up to 200 statements by position, each in the evidence shape ``POST /lookup`` sends
(:class:`heresay_client.lookup.SaidStatement`) with its claimant's kind, the proposition it makes when the read names a
told event, and the statements that relay it. ``groups`` counts each of the page's claimants' statements to 1,000,
``more`` past it. Nothing here is a verdict.

As everywhere in this client, an answer is read tolerantly: a field it does not know is ignored, and a value it does
not know is kept as the string it was sent.
"""

from dataclasses import dataclass
from typing import Any

from heresay_client.lookup import SaidStatement
from heresay_client.types import Stamp, _bool, _int, _list, _object, _str


@dataclass(frozen=True)
class SaidClaimant:
    """A claimant as the page groups by it: its entity, and the kind of claimant it is on the statement
    (``source_document``, ``mention``, ``unnamed``, ``speaker`` or ``told``)."""

    entity: str
    kind: str

    @classmethod
    def read(cls, body: Any) -> "SaidClaimant":
        return cls(_str(body, "entity"), _str(body, "kind"))


@dataclass(frozen=True)
class SaidGroup:
    """How many statements one claimant makes under the read's key and filters, to 1,000; ``more`` past it."""

    claimant: SaidClaimant
    count: int
    more: bool

    @classmethod
    def read(cls, body: Any) -> "SaidGroup":
        return cls(SaidClaimant.read(_object(body, "claimant")), _int(body, "count"), _bool(body, "more"))


@dataclass(frozen=True)
class Relayed:
    """A statement that relays a listed one (the page reporting what someone said), and its claimant."""

    statement: str
    claimant: SaidClaimant

    @classmethod
    def read(cls, body: Any) -> "Relayed":
        return cls(_str(body, "statement"), SaidClaimant.read(_object(body, "claimant")))


@dataclass(frozen=True)
class ClaimedStatement:
    """One listed statement: the evidence ``POST /lookup`` shows of it, its claimant's kind, the proposition it makes
    (None when the read named a proposition alone) and the relays of it."""

    evidence: SaidStatement
    claimant_kind: str
    proposition: str | None
    relayed_by: tuple[Relayed, ...]

    @classmethod
    def read(cls, body: Any) -> "ClaimedStatement":
        return cls(
            evidence=SaidStatement.read(body),
            claimant_kind=_str(body, "claimant_kind"),
            proposition=_str(body, "proposition", optional=True),
            relayed_by=tuple(Relayed.read(relay) for relay in _list(body, "relayed_by", optional=True)),
        )


@dataclass(frozen=True)
class SaidPage:
    """A page of ``POST /lookup/said``: its statements, the groups of its claimants, and the cursor of the next page
    (None on the last), each page read at the first page's store state."""

    statements: tuple[ClaimedStatement, ...]
    groups: tuple[SaidGroup, ...]
    next_cursor: str | None
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "SaidPage":
        return cls(
            statements=tuple(ClaimedStatement.read(statement) for statement in _list(body, "statements")),
            groups=tuple(SaidGroup.read(group) for group in _list(body, "groups")),
            next_cursor=_str(body, "next_cursor", nullable=True),
            stamp=Stamp.read(_object(body, "stamp")),
        )
