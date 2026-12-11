"""``POST /reading/reached`` (contract 1.42, experimental): whether Heresay has read everything this product told up to a
store state (`api-contract.md`; Heresay's `docs/decisions/claims-flow.md`, 4).

A caller notes the store state of its last tell, polls until ``reached``, and past its own deadline pins
``reached_through`` and says its read was incomplete. The deadline is the caller's; Heresay only answers.

As everywhere in this client, an answer is read tolerantly: a field it does not know is ignored.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from heresay_client.types import Stamp, _bool, _instant, _int, _object, _str, _time


@dataclass(frozen=True)
class ReachedEnds:
    """How the counted units ended: read, refused or failed by their route's reader, or read by no route."""

    read: int
    refused: int
    failed: int
    not_read: int

    @classmethod
    def read_from(cls, body: Any) -> ReachedEnds:
        return cls(_int(body, "read"), _int(body, "refused"), _int(body, "failed"), _int(body, "not_read"))


@dataclass(frozen=True)
class ReachedPending:
    """The units still to be read past the watermark: ``count`` of them, up to ``through``, and ``more`` when the count
    met its bound short of the state asked for. When ``why`` is set (``rules_differ``: the follower is walking the
    product again under new rules) none of the three is given."""

    count: int | None
    more: bool | None
    through: int | None
    why: str | None

    @classmethod
    def read(cls, body: Any) -> ReachedPending:
        return cls(
            count=_int(body, "count", nullable=True, optional=True),
            more=_bool(body, "more", nullable=True, optional=True),
            through=_int(body, "through", nullable=True, optional=True),
            why=_str(body, "why", nullable=True, optional=True),
        )


@dataclass(frozen=True)
class ReachedHeld:
    """A cap holds a route that holds a pending unit, until ``until`` at the soonest."""

    by: str
    until: datetime

    @classmethod
    def read(cls, body: Any) -> ReachedHeld:
        return cls(_str(body, "by"), _instant(_str(body, "until")))


@dataclass(frozen=True)
class ReadingReached:
    """Whether every unit this product told at or below the store state asked for has reached an end (``reached``);
    the watermark it may pin (``reached_through``, None before the follower first walked the product); the follower's
    last pass that walked the watermark (``checked_at``, which may have left it where it was, held by a pending unit)
    and its last beat (``follower_beat_at``), so a stalled follower is seen; what is pending past the watermark and how
    the units ended (``ends``, None with ``pending.why``, or when no route reads the product); a cap that holds a
    pending route (``held``); and whether no reading route or import reads this product and the follower never walked it
    (``read_by_no_route``), which is reached at every state with nothing counted."""

    reached: bool
    read_by_no_route: bool
    reached_through: int | None
    checked_at: datetime | None
    follower_beat_at: datetime | None
    pending: ReachedPending
    ends: ReachedEnds | None
    held: ReachedHeld | None
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> ReadingReached:
        ends = _object(body, "ends", nullable=True)
        held = _object(body, "held", nullable=True)
        return cls(
            reached=_bool(body, "reached"),
            read_by_no_route=_bool(body, "read_by_no_route"),
            reached_through=_int(body, "reached_through", nullable=True),
            checked_at=_time(_str(body, "checked_at", nullable=True)),
            follower_beat_at=_time(_str(body, "follower_beat_at", nullable=True)),
            pending=ReachedPending.read(_object(body, "pending")),
            ends=None if ends is None else ReachedEnds.read_from(ends),
            held=None if held is None else ReachedHeld.read(held),
            stamp=Stamp.read(_object(body, "stamp")),
        )
