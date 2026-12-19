"""The wire contract's request and response shapes, as the client sends and reads them (`api-contract.md`).

The client is a tolerant reader: a response field it does not know is ignored, and an enum value it does not know is
kept as the string it was sent, so a service that adds to its contract within a major never breaks it.
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any


class Misshapen(ValueError):
    """An answer that does not match the contract: a field missing, of the wrong JSON type, or a value that does not
    parse. The client raises it as ``HeresayError("unexpected_response")``; nothing else is, so a bug in the client's
    own code is never reported as the service's."""


# --- Times --------------------------------------------------------------------------------------------------------


def wire_time(value: datetime) -> str:
    """A time as the contract writes it: RFC 3339 in UTC, ending in ``Z``.

    :raises ValueError: the time has no time zone, so which instant it names is unknown
    """
    if value.tzinfo is None:
        raise ValueError("a time sent to Heresay must carry its time zone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _instant(value: str) -> datetime:
    """A time as the contract sends it, RFC 3339 with its offset. One without an offset names no instant.

    :raises Misshapen: the value does not parse, or carries no offset
    """
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise Misshapen(f"{value!r} is not an RFC 3339 time") from error
    if parsed.tzinfo is None:
        raise Misshapen(f"{value!r} carries no time zone")
    return parsed


def _time(value: str | None) -> datetime | None:
    return None if value is None else _instant(value)


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise Misshapen(f"{value!r} is not a calendar day") from error


def _day_or_none(value: str | None) -> date | None:
    return None if value is None else _day(value)


# --- Reading a field ----------------------------------------------------------------------------------------------

# Each reader below takes one field of an answer and checks its JSON type, so a wrong-typed field is refused where it
# is read rather than handed to the caller. ``nullable`` lets the field be null; ``optional`` lets it be absent, read
# as ``default``, and is given only where the contract leaves a field out (a tell's answer omits what does not apply):
# absent and null mean different things. A refusal is a Misshapen, which the client raises as ``unexpected_response``.
# A JSON boolean is never read as a number, though Python counts ``bool`` as an ``int``, and a number is finite.


def _field(body: Any, name: str, kinds: tuple[type, ...], *, nullable: bool, optional: bool, default: Any) -> Any:
    if not isinstance(body, dict):
        raise Misshapen(f"an object was expected to hold {name}, not {type(body).__name__}")
    if name not in body:
        if optional:
            return default
        raise Misshapen(f"{name} is missing")
    value = body[name]
    if value is None and nullable:
        return None
    if not isinstance(value, kinds) or (isinstance(value, bool) and bool not in kinds):
        raise Misshapen(f"{name} is {type(value).__name__}, not {' or '.join(kind.__name__ for kind in kinds)}")
    if isinstance(value, float) and not math.isfinite(value):
        raise Misshapen(f"{name} is {value}, not a finite number")
    return value


def _str(body: Any, name: str, *, nullable: bool = False, optional: bool = False) -> Any:
    return _field(body, name, (str,), nullable=nullable, optional=optional, default=None)


def _int(body: Any, name: str, *, nullable: bool = False, optional: bool = False) -> Any:
    return _field(body, name, (int,), nullable=nullable, optional=optional, default=None)


def _number(body: Any, name: str, *, nullable: bool = False, optional: bool = False) -> Any:
    return _field(body, name, (int, float), nullable=nullable, optional=optional, default=None)


def _bool(body: Any, name: str, *, nullable: bool = False, optional: bool = False, default: Any = None) -> Any:
    return _field(body, name, (bool,), nullable=nullable, optional=optional, default=default)


def _object(body: Any, name: str, *, nullable: bool = False) -> Any:
    return _field(body, name, (dict,), nullable=nullable, optional=False, default=None)


def _list(body: Any, name: str, *, optional: bool = False) -> list[Any]:
    value: list[Any] = _field(body, name, (list,), nullable=False, optional=optional, default=[])
    return value


def _strings(body: Any, name: str, *, optional: bool = False) -> list[str]:
    """A list of strings, each checked."""
    values = _list(body, name, optional=optional)
    for value in values:
        if not isinstance(value, str):
            raise Misshapen(f"{name} holds {type(value).__name__}, not str")
    return list(values)


# --- Common -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stamp:
    """What every success response carries: the policy it was read under and the store state it saw or wrote, the
    viewer the call read as and the service's environment. The last two are sent from contract 1.6, and this client
    states a later minor, so a stamp without either is misshapen."""

    policy: str | None
    policy_version: str | None
    store_state: int
    latest_store_state: int
    behind: bool
    contract: str
    viewer: str
    environment: str

    @classmethod
    def read(cls, body: dict[str, Any]) -> "Stamp":
        return cls(
            policy=_str(body, "policy", nullable=True),
            policy_version=_str(body, "policy_version", nullable=True),
            store_state=_int(body, "store_state"),
            latest_store_state=_int(body, "latest_store_state"),
            behind=_bool(body, "behind"),
            contract=_str(body, "contract"),
            viewer=_str(body, "viewer"),
            environment=_str(body, "environment"),
        )


@dataclass(frozen=True)
class ServedContract:
    version: str
    status: str
    sunset: date | None


@dataclass(frozen=True)
class Handshake:
    """``GET /contract``: which contract versions the service serves, to which product, in which environment."""

    service: str
    environment: str
    product: str
    roles: list[str]
    contracts: list[ServedContract]
    default_policy: str | None
    default_policy_version: str | None
    store_state: int

    @classmethod
    def read(cls, body: dict[str, Any]) -> "Handshake":
        return cls(
            service=_str(body, "service"),
            environment=_str(body, "environment"),
            product=_str(body, "product"),
            roles=_strings(body, "roles"),
            contracts=[
                ServedContract(
                    version=_str(served, "version"),
                    status=_str(served, "status"),
                    sunset=_day_or_none(_str(served, "sunset", nullable=True, optional=True)),
                )
                for served in _list(body, "contracts")
            ],
            default_policy=_str(body, "default_policy", nullable=True),
            default_policy_version=_str(body, "default_policy_version", nullable=True),
            store_state=_int(body, "store_state"),
        )


# --- Readers ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reader:
    reader: str
    created: bool
    stamp: Stamp


# --- Relations ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RelationDeclared:
    """A declared relation, named by ``relation`` in the product's statements; ``created`` is false when the same
    body was declared before."""

    relation: str
    created: bool
    stamp: Stamp


@dataclass(frozen=True)
class Relation:
    """A relation a statement may name: a curated one, or the caller's own declared one. ``means`` is None once
    erased, and for a curated relation, whose meaning is in the curation files: ``means_digest`` is its SHA-256.
    ``declared_at`` is None for a curated relation. A curated relation's ``subject_kinds``, ``object_kinds`` and
    ``qualifiers`` are hints, never checked."""

    relation: str
    curated: bool
    means: str | None
    subject: str
    object: str
    object_schemes: tuple[str, ...]
    declared_at: datetime | None
    means_digest: str | None = None
    subject_kinds: tuple[str, ...] = ()
    object_kinds: tuple[str, ...] = ()
    qualifiers: tuple[str, ...] = ()

    @classmethod
    def read(cls, body: dict[str, Any]) -> "Relation":
        return cls(
            relation=_str(body, "relation"),
            curated=_bool(body, "curated"),
            means=_str(body, "means", nullable=True),
            subject=_str(body, "subject"),
            object=_str(body, "object"),
            object_schemes=tuple(_strings(body, "object_schemes")),
            declared_at=_time(_str(body, "declared_at", nullable=True, optional=True)),
            means_digest=_str(body, "means_digest", nullable=True, optional=True),
            subject_kinds=tuple(_strings(body, "subject_kinds", optional=True)),
            object_kinds=tuple(_strings(body, "object_kinds", optional=True)),
            qualifiers=tuple(_strings(body, "qualifiers", optional=True)),
        )


@dataclass(frozen=True)
class Relations:
    relations: tuple[Relation, ...]
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "Relations":
        items = _list(body, "relations")
        return cls(tuple(Relation.read(item) for item in items), Stamp.read(_object(body, "stamp")))


# --- Utterances ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Identifier:
    """A value in a scheme, as the product issued or learned it: ``Identifier("isrc", "USSM17800123")``."""

    scheme: str
    value: str

    def wire(self) -> dict[str, Any]:
        return {"scheme": self.scheme, "value": self.value}


@dataclass(frozen=True)
class EntityTerm:
    """An entity, named by its ``en_`` id or by typed identifiers, exactly one. From contract 1.5, and so at the
    minor this client states, identifiers resolve through curated schemes: one in a scheme curation flags "names one" (a MusicBrainz
    recording) meets the entity a world claim gives it, one in a curated scheme without the flag (an ISRC) joins
    nothing and is only claimed, and one in the product's own scheme meets the entity this product's own claims give
    it. Where none matches, a new entity is minted."""

    entity: str | None = None
    identifiers: tuple[Identifier, ...] = ()

    def __post_init__(self) -> None:
        if (self.entity is None) == (not self.identifiers):
            raise ValueError("an entity is named by its id or by identifiers, exactly one")

    def wire(self) -> dict[str, Any]:
        if self.entity is not None:
            return {"entity": self.entity}
        return {"identifiers": [identifier.wire() for identifier in self.identifiers]}


@dataclass(frozen=True)
class StatementTerm:
    """A statement this product may see, by its ``st_`` id, such as an utterance a witnessed statement is about."""

    statement: str

    def wire(self) -> dict[str, Any]:
        return {"statement": self.statement}


@dataclass(frozen=True)
class ValueTerm:
    """A typed value: a number, or a time or period given by one or both ends. There is no text form, since a value
    is never sent as prose."""

    number: Decimal | int | None = None
    time_from: datetime | None = None
    time_to: datetime | None = None

    def __post_init__(self) -> None:
        if (self.number is None) == (self.time_from is None and self.time_to is None):
            raise ValueError("a value is a number or a time, exactly one")
        if isinstance(self.number, Decimal) and not self.number.is_finite():
            raise ValueError("a value's number must be finite")

    def wire(self) -> dict[str, Any]:
        value: dict[str, Any] = {}
        if self.number is not None:
            # Plain decimal in a string, as the contract takes it: no exponent, and no precision lost to a float.
            value["number"] = format(Decimal(self.number), "f")
        if self.time_from is not None:
            value["time_from"] = wire_time(self.time_from)
        if self.time_to is not None:
            value["time_to"] = wire_time(self.time_to)
        return {"value": value}


@dataclass(frozen=True)
class AboutItem:
    """One of this product's own statements about an utterance: a relation it declared with subject ``utterance``,
    and its object."""

    relation: str
    object: EntityTerm | ValueTerm

    def wire(self) -> dict[str, Any]:
        return {"relation": self.relation, "object": self.object.wire()}


def _with_run(body: dict[str, Any], run: str | None) -> dict[str, Any]:
    """A tell's body with its run, where it has one: a body without one is sent as it was before contract 1.42."""
    return body if run is None else {**body, "run": run}


@dataclass(frozen=True)
class Utterance:
    """One aired segment, as ``POST /tell/utterance`` takes it. ``audience`` is ``world`` or ``product``, set from
    the venue's access when it aired; at least one of the two times is given. Listener names and counts have no
    field: the service refuses them."""

    reader: str
    audience: str
    speaker: EntityTerm
    text: str
    started_at: datetime | None = None
    ended_at: datetime | None = None
    said_in: EntityTerm | None = None
    on_behalf_of: EntityTerm | None = None
    about: tuple[AboutItem, ...] = ()
    #: The run this belongs to, the product's own id for one task (contract 1.42): sent only when given, so a call
    #: without one is sent as before.
    run: str | None = None

    def wire(self) -> dict[str, Any]:
        return _with_run(
            {
                "reader": self.reader,
                "audience": self.audience,
                "speaker": self.speaker.wire(),
                "said_in": None if self.said_in is None else self.said_in.wire(),
                "on_behalf_of": None if self.on_behalf_of is None else self.on_behalf_of.wire(),
                "started_at": None if self.started_at is None else wire_time(self.started_at),
                "ended_at": None if self.ended_at is None else wire_time(self.ended_at),
                "text": self.text,
                "about": [item.wire() for item in self.about],
            },
            self.run,
        )


@dataclass(frozen=True)
class ResolvedEntity:
    """The entity a term named, and whether it was found by an identifier or minted."""

    entity: str
    resolved_by: str


@dataclass(frozen=True)
class AboutTold:
    """One ``about`` statement as written. ``object`` is None for a typed value."""

    index: int
    statement: str
    object: ResolvedEntity | None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "AboutTold":
        given = _object(body, "object", nullable=True)
        return cls(
            index=_int(body, "index"),
            statement=_str(body, "statement"),
            object=None if given is None else ResolvedEntity(_str(given, "entity"), _str(given, "resolved_by")),
        )


@dataclass(frozen=True)
class UtteranceTold:
    """A kept utterance. ``document`` is the kept words of a world utterance, and None for a product one.
    ``utterance`` is None only on a replay whose first answer was cleared, as for :class:`FetchTold`, and ``about`` is
    then empty."""

    utterance: str | None
    document: str | None
    about: tuple[AboutTold, ...]
    replayed: bool
    stamp: Stamp


# --- Tells --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    """A fetched page's extracted text, or its ``sha256`` alone when this product can already read it."""

    text: str | None = None
    sha256: str | None = None
    mime_type: str | None = None

    def wire(self) -> dict[str, Any]:
        return {"text": self.text, "sha256": self.sha256, "mime_type": self.mime_type}


@dataclass(frozen=True)
class Published:
    """When a page says it was published, as written, and how precisely (contract 1.48): ``Published("2026-12-09",
    "day")`` is a calendar date, never an instant. ``time`` is ``YYYY``, ``YYYY-MM``, ``YYYY-MM-DD`` or a time of day
    with its UTC offset (``2026-12-09T10:30+01:00``); ``precision`` is ``year``, ``month``, ``day``, ``hour`` or
    ``minute``, no finer than the time is written."""

    time: str
    precision: str

    def wire(self) -> dict[str, Any]:
        return {"time": self.time, "precision": self.precision}


@dataclass(frozen=True)
class Fetch:
    """One fetch, as ``POST /tell/fetch`` takes it. ``document`` is given exactly when ``outcome`` is ``read``."""

    reader: str
    url_requested: str
    retrieved_at: datetime
    outcome: str
    url_final: str | None = None
    witness_audience: str = "world"
    reason: str | None = None
    chars_read: int | None = None
    chars_total: int | None = None
    search: str | None = None
    published_at: datetime | None = None
    etag: str | None = None
    last_modified: datetime | None = None
    document: Document | None = None
    #: The run this belongs to, the product's own id for one task (contract 1.42): sent only when given, so a call
    #: without one is sent as before.
    run: str | None = None
    #: When the page says it was published, as written (contract 1.48): sent only when given, so a fetch without it
    #: is sent as before.
    published: Published | None = None

    def wire(self) -> dict[str, Any]:
        body = _with_run(self._wire(), self.run)
        return body if self.published is None else {**body, "published": self.published.wire()}

    def _wire(self) -> dict[str, Any]:
        return {
            "reader": self.reader,
            "witness_audience": self.witness_audience,
            "url_requested": self.url_requested,
            "url_final": self.url_final,
            "retrieved_at": wire_time(self.retrieved_at),
            "outcome": self.outcome,
            "reason": self.reason,
            "chars_read": self.chars_read,
            "chars_total": self.chars_total,
            "search": self.search,
            "published_at": None if self.published_at is None else wire_time(self.published_at),
            "etag": self.etag,
            "last_modified": None if self.last_modified is None else wire_time(self.last_modified),
            "document": None if self.document is None else self.document.wire(),
        }


@dataclass(frozen=True)
class FetchTold:
    """A kept fetch. ``request`` is None only on a replay whose first answer was cleared, 30 days after it was
    given: the fetch is kept, and ``stamp`` names the store state it was written at, but its ids are not returned."""

    request: str | None
    document: str | None
    document_new: bool | None
    replayed: bool
    stamp: Stamp


@dataclass(frozen=True)
class TextSegment:
    """A part's own text, between its children (contract 1.34). A part of these alone is a leaf."""

    text: str

    def wire(self) -> dict[str, Any]:
        return {"text": self.text}


@dataclass(frozen=True)
class ChildSegment:
    """A child part a part holds, by its address: the hex SHA-256 of the text the child stands for (contract 1.34)."""

    part: str

    def wire(self) -> dict[str, Any]:
        return {"part": self.part}


#: One segment of a part, in order.
type Segment = TextSegment | ChildSegment


@dataclass(frozen=True)
class PartTold:
    """A kept part (contract 1.34): its address, the hex SHA-256 of the text it stands for, which the teller compares
    with its own; its length in characters; and whether this product had not told it before."""

    address: str
    chars: int
    new: bool
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "PartTold":
        return cls(_str(body, "address"), _int(body, "chars"), _bool(body, "new"), Stamp.read(_object(body, "stamp")))


@dataclass(frozen=True)
class PartsHeld:
    """Which of the addresses asked after are parts this product told and the service still holds (contract 1.34)."""

    held: list[str]
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "PartsHeld":
        return cls(_strings(body, "held"), Stamp.read(_object(body, "stamp")))


@dataclass(frozen=True)
class SearchResult:
    rank: int
    url: str
    title: str | None
    snippet: str | None = None
    score: float | None = None

    def wire(self) -> dict[str, Any]:
        """The result as a tell sends it. A title may read as None only once erased, so a tell must give one.

        :raises ValueError: the result has no title
        """
        if self.title is None:
            raise ValueError("a search result told to Heresay needs its title")
        return {"rank": self.rank, "url": self.url, "title": self.title, "snippet": self.snippet, "score": self.score}

    @classmethod
    def read(cls, body: dict[str, Any]) -> "SearchResult":
        return cls(
            rank=_int(body, "rank"),
            url=_str(body, "url"),
            title=_str(body, "title", nullable=True),
            snippet=_str(body, "snippet", nullable=True),
            score=_number(body, "score", nullable=True),
        )


@dataclass(frozen=True)
class Search:
    """One search, as ``POST /tell/search`` takes it, including one that found nothing. A search is always the
    product's own, so its audience is not a choice."""

    reader: str
    provider: str
    query: str
    scope: dict[str, Any]
    retrieved_at: datetime
    results: list[SearchResult]
    duration_ms: int | None = None
    error: str | None = None
    degradation: dict[str, Any] | None = None
    #: The run this belongs to, the product's own id for one task (contract 1.42): sent only when given, so a call
    #: without one is sent as before.
    run: str | None = None

    def wire(self) -> dict[str, Any]:
        return _with_run(self._wire(), self.run)

    def _wire(self) -> dict[str, Any]:
        return {
            "reader": self.reader,
            "audience": "product",
            "provider": self.provider,
            "query": self.query,
            "scope": self.scope,
            "retrieved_at": wire_time(self.retrieved_at),
            "duration_ms": self.duration_ms,
            "result_count": len(self.results),
            "error": self.error,
            "degradation": self.degradation,
            "results": [result.wire() for result in self.results],
        }


@dataclass(frozen=True)
class SearchTold:
    """A kept search. ``event`` is None only on a replay whose first answer was cleared, as for :class:`FetchTold`."""

    event: str | None
    replayed: bool
    stamp: Stamp


@dataclass(frozen=True)
class Witnessed:
    """One witnessed statement, as ``POST /tell/witnessed`` takes it: a subject, one of this product's declared
    relations by name, an object, and its valid time, either end of which may be unknown."""

    subject: EntityTerm | StatementTerm
    relation: str
    object: EntityTerm | ValueTerm
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    def wire(self) -> dict[str, Any]:
        body: dict[str, Any] = {"subject": self.subject.wire(), "relation": self.relation, "object": self.object.wire()}
        if self.valid_from is not None or self.valid_to is not None:
            body["valid"] = {
                "from": None if self.valid_from is None else wire_time(self.valid_from),
                "to": None if self.valid_to is None else wire_time(self.valid_to),
            }
        return body


@dataclass(frozen=True)
class WitnessedObject:
    """The entity a statement's object named, and whether its identifiers found it (``identifier``) or it was made
    (``minted``)."""

    entity: str
    resolved_by: str


@dataclass(frozen=True)
class WitnessedStatement:
    """One kept witnessed statement, at ``index`` in the tell. ``object`` is None for a value object."""

    index: int
    statement: str
    object: WitnessedObject | None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "WitnessedStatement":
        named = _object(body, "object", nullable=True)
        return cls(
            index=_int(body, "index"),
            statement=_str(body, "statement"),
            object=None if named is None else WitnessedObject(_str(named, "entity"), _str(named, "resolved_by")),
        )


@dataclass(frozen=True)
class WitnessedTold:
    """Kept witnessed statements, in the order told. ``statements`` is None only on a replay whose first answer was
    cleared, as for :class:`FetchTold`."""

    statements: tuple[WitnessedStatement, ...] | None
    replayed: bool
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "WitnessedTold":
        replayed = _bool(body, "replayed", optional=True, default=False)
        cleared = isinstance(body, dict) and "statements" not in body and replayed is True
        return cls(
            statements=None if cleared else tuple(WitnessedStatement.read(item) for item in _list(body, "statements")),
            replayed=replayed,
            stamp=Stamp.read(_object(body, "stamp")),
        )


# --- Reader statements (contract 1.2) -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """Character offsets ``[start, end)`` into a kept document's text, as Python ``str`` indices count them."""

    start: int
    end: int

    def wire(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end}


@dataclass(frozen=True)
class Mention:
    """The words a statement uses for an entity: a ``span`` of the document, or in a product statement the reader's
    own ``words``, exactly one. ``role`` is ``subject``, ``object`` or ``qualifier``, the place a term naming it by
    ``ref`` takes. Its entity is the one ``entity`` names, else the one its ``identifiers`` name (through curated
    schemes), else a new one. ``kind`` names the curated kind the reader says that entity is (contract 1.7): the
    service states it as a kind claim made by the document."""

    ref: str
    role: str
    span: Span | None = None
    words: str | None = None
    entity: str | None = None
    identifiers: tuple[Identifier, ...] = ()
    kind: str | None = None

    def __post_init__(self) -> None:
        if (self.span is None) == (self.words is None):
            raise ValueError("a mention is a span or words, exactly one")
        if self.entity is not None and self.identifiers:
            raise ValueError("a mention names its entity by id or by identifiers, not both")

    def wire(self) -> dict[str, Any]:
        body: dict[str, Any] = {"ref": self.ref, "role": self.role}
        if self.span is not None:
            body["span"] = self.span.wire()
        if self.words is not None:
            body["words"] = self.words
        if self.entity is not None:
            body["entity"] = self.entity
        if self.identifiers:
            body["identifiers"] = [identifier.wire() for identifier in self.identifiers]
        if self.kind is not None:
            body["kind"] = {"sort": "kind", "name": self.kind}
        return body


@dataclass(frozen=True)
class MentionRef:
    """A term naming one of the statement's mentions by its ``ref``."""

    mention: str

    def wire(self) -> dict[str, Any]:
        return {"mention": self.mention}


@dataclass(frozen=True)
class NamedTerm:
    """A curated term in force, by its sort (``role`` or ``kind``) and name, such as the role ``producer``."""

    sort: str
    name: str

    def wire(self) -> dict[str, Any]:
        return {"term": {"sort": self.sort, "name": self.name}}


@dataclass(frozen=True)
class TypedValue:
    """A typed value with the curated kind it is of, when known: a :class:`ValueTerm` and a kind's name."""

    value: ValueTerm
    kind: str | None = None

    def wire(self) -> dict[str, Any]:
        body = self.value.wire()
        if self.kind is not None:
            body["value"]["kind"] = self.kind
        return body


#: A subject: a mention, an entity by id, or a curated term. An object or a qualifier's value may also be a value.
ReaderTerm = MentionRef | EntityTerm | NamedTerm | ValueTerm | TypedValue


def _reader_term(term: ReaderTerm) -> dict[str, Any]:
    if isinstance(term, EntityTerm) and term.identifiers:
        # In this call identifiers belong to a mention, which keeps the words they were read from.
        raise ValueError("a reader statement names an entity by id here; give identifiers on a mention")
    return term.wire()


@dataclass(frozen=True)
class DocumentClaimant:
    """The kept document itself makes the statement: the page's own voice."""

    def wire(self) -> dict[str, Any]:
        return {"kind": "source_document"}


@dataclass(frozen=True)
class MentionClaimant:
    """Someone the document names makes the statement (contract 1.4): ``mention`` is the ref of the statement's
    mention of role ``claimant``, the words naming them, which in a world statement is a span."""

    mention: str

    def wire(self) -> dict[str, Any]:
        return {"kind": "mention", "mention": self.mention}


@dataclass(frozen=True)
class UnnamedClaimant:
    """Someone the document does not name makes the statement (contract 1.4): "is considered", "it is said". The
    service mints an entity for each such statement: nothing says two unnamed speakers are one."""

    def wire(self) -> dict[str, Any]:
        return {"kind": "unnamed"}


@dataclass(frozen=True)
class SpeakerClaimant:
    """The speaker of the aired line the tell reads makes the statement (contract 1.5): the tell's ``source_event`` is
    a world utterance and ``document`` its kept words. The service fills in who spoke, when, on which venue and for
    whom, from the utterance, so the statement gives no ``said_at``. On an aired line the speaker is the outer voice
    a chain of relays ends at, as the document is on a page."""

    def wire(self) -> dict[str, Any]:
        return {"kind": "speaker"}


#: Who makes a reader statement. A claimant other than the document or the speaker is relayed: a
#: :class:`ReaderRelay` of the same tell is about the statement.
Claimant = DocumentClaimant | MentionClaimant | UnnamedClaimant | SpeakerClaimant


@dataclass(frozen=True)
class ReaderQualifier:
    """A qualifier: a curated relation the statement's relation takes, by name, and its value."""

    relation: str
    value: ReaderTerm

    def wire(self) -> dict[str, Any]:
        return {"relation": self.relation, "value": _reader_term(self.value)}


@dataclass(frozen=True)
class ReaderStatement:
    """One statement a reader read from a kept document, as ``POST /tell/statements`` takes it.

    A ``world`` statement quotes: ``relation`` and every qualifier's relation are curated relations in force, and the
    excerpt and every mention are spans. A ``product`` statement may name this product's declared relation or give
    ``relation_literal``, its own phrase, use mentions given as words, and set ``world_requested``. The claimant is
    the document itself unless ``claimant`` says otherwise (contract 1.4), and then a :class:`ReaderRelay` of the same
    tell must be about this statement. ``excerpt_text``, when given, must be the excerpt's words, which the service
    copies anyway. ``stance`` is ``asserts`` or ``denies``: a statement that reports is a :class:`ReaderRelay`.
    """

    audience: str
    excerpt: Span
    subject: ReaderTerm
    object: ReaderTerm
    relation: str | None = None
    relation_literal: str | None = None
    qualifiers: tuple[ReaderQualifier, ...] = ()
    mentions: tuple[Mention, ...] = ()
    stance: str = "asserts"
    excerpt_text: str | None = None
    said_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    world_requested: bool = False
    claimant: Claimant = DocumentClaimant()

    def __post_init__(self) -> None:
        if (self.relation is None) == (self.relation_literal is None):
            raise ValueError("a statement names a relation or a relation literal, exactly one")

    def wire(self) -> dict[str, Any]:
        excerpt = self.excerpt.wire()
        if self.excerpt_text is not None:
            excerpt["text"] = self.excerpt_text
        proposition: dict[str, Any] = {"subject": _reader_term(self.subject), "object": _reader_term(self.object)}
        if self.relation is not None:
            proposition["relation"] = self.relation
        else:
            proposition["relation_literal"] = self.relation_literal
        proposition["qualifiers"] = [qualifier.wire() for qualifier in self.qualifiers]
        body: dict[str, Any] = {
            "audience": self.audience,
            "claimant": self.claimant.wire(),
            "stance": self.stance,
            "said_at": None if self.said_at is None else wire_time(self.said_at),
            "excerpt": excerpt,
            "mentions": [mention.wire() for mention in self.mentions],
            "proposition": proposition,
        }
        if self.world_requested:
            body["world_requested"] = True
        if self.valid_from is not None or self.valid_to is not None:
            body["valid"] = {
                "from": None if self.valid_from is None else wire_time(self.valid_from),
                "to": None if self.valid_to is None else wire_time(self.valid_to),
            }
        return body


@dataclass(frozen=True)
class ReaderRelay:
    """A statement that ``reports`` another statement of the same tell (contract 1.4): "the magazine reports that the
    legend says X" is the legend's statement of X and this relay of it, never X in the magazine's voice.

    ``relays`` is the index in the tell of the statement it is about, which comes before it and whose claimant is not
    the document. Its excerpt is the words that attribute (``the legend says``); its only mention is its claimant's,
    when that is a :class:`MentionClaimant`. A world relay is about a world statement. It has no proposition, no valid
    time and no request for the world.
    """

    audience: str
    excerpt: Span
    relays: int
    claimant: Claimant = DocumentClaimant()
    mentions: tuple[Mention, ...] = ()
    excerpt_text: str | None = None
    said_at: datetime | None = None

    def wire(self) -> dict[str, Any]:
        excerpt = self.excerpt.wire()
        if self.excerpt_text is not None:
            excerpt["text"] = self.excerpt_text
        body: dict[str, Any] = {
            "audience": self.audience,
            "claimant": self.claimant.wire(),
            "stance": "reports",
            "said_at": None if self.said_at is None else wire_time(self.said_at),
            "excerpt": excerpt,
            "mentions": [mention.wire() for mention in self.mentions],
            "relays": {"statement": {"index": self.relays}},
        }
        return body


@dataclass(frozen=True)
class MentionResolved:
    """The entity a mention resolved to: ``given`` by its id, ``identifier`` when an identifier found it, or
    ``minted``."""

    ref: str
    entity: str
    resolved_by: str


@dataclass(frozen=True)
class ReaderStatementTold:
    """One kept reader statement, at ``index`` in the tell, with its proposition and each mention's entity. A relay
    has no proposition and names at ``relays`` the statement it is about; ``claimant`` is the claimant's entity when
    it is not the document (contract 1.4), the speaker's among them."""

    index: int
    statement: str
    proposition: str | None
    mentions: tuple[MentionResolved, ...]
    relays: str | None = None
    claimant: str | None = None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "ReaderStatementTold":
        return cls(
            index=_int(body, "index"),
            statement=_str(body, "statement"),
            proposition=_str(body, "proposition", nullable=True),
            mentions=tuple(
                MentionResolved(_str(item, "ref"), _str(item, "entity"), _str(item, "resolved_by"))
                for item in _list(body, "mentions")
            ),
            relays=_str(body, "relays", optional=True),
            claimant=_str(body, "claimant", optional=True),
        )


@dataclass(frozen=True)
class StatementsTold:
    """Kept reader statements, in the order told. ``statements`` is None only on a replay whose first answer was
    cleared, as for :class:`FetchTold`."""

    statements: tuple[ReaderStatementTold, ...] | None
    replayed: bool
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "StatementsTold":
        replayed = _bool(body, "replayed", optional=True, default=False)
        cleared = isinstance(body, dict) and "statements" not in body and replayed is True
        return cls(
            statements=None if cleared else tuple(ReaderStatementTold.read(item) for item in _list(body, "statements")),
            replayed=replayed,
            stamp=Stamp.read(_object(body, "stamp")),
        )


@dataclass(frozen=True)
class PassageTold:
    """A passage a formal reading was read from: its key, its statement, and whether this tell wrote it."""

    key: str
    statement: str
    new: bool

    @classmethod
    def read(cls, body: dict[str, Any]) -> "PassageTold":
        return cls(_str(body, "key"), _str(body, "statement"), _bool(body, "new"))


@dataclass(frozen=True)
class FactTold:
    """One fact of a formal reading, by its place among those sent and its own id: its formal version's statement,
    or None where its passage was refused (a loss says why)."""

    index: int
    id: str
    statement: str | None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "FactTold":
        return cls(_int(body, "index"), _str(body, "id"), _str(body, "statement", nullable=True))


@dataclass(frozen=True)
class LossTold:
    """What of a fact the service could not hold: the fact's id, where in it (``path``), what was lost (``what``),
    what became of it (``effect``) and why (``why``, such as ``not_a_span``, ``off_scale``, ``speakers_apart`` or
    ``out_of_shape``). Each is text, never a closed list here: the service's format declares the kinds of loss, and a
    kind added there reaches this client as it is."""

    fact: str
    path: str
    what: str
    effect: str
    why: str

    @classmethod
    def read(cls, body: dict[str, Any]) -> "LossTold":
        return cls(_str(body, "fact"), _str(body, "path"), _str(body, "what"), _str(body, "effect"), _str(body, "why"))


@dataclass(frozen=True)
class FormalTold:
    """A kept formal reading (contract 1.48): its passages, each fact's formal version, the names written, what a
    replaced reader version's reading of the document lost, and every loss. Each list is None only on a replay whose
    first answer was cleared, as for :class:`FetchTold`."""

    passages: tuple[PassageTold, ...] | None
    facts: tuple[FactTold, ...] | None
    names: tuple[str, ...] | None
    withdrawn: tuple[str, ...] | None
    losses: tuple[LossTold, ...] | None
    replayed: bool
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "FormalTold":
        replayed = _bool(body, "replayed", optional=True, default=False)
        if isinstance(body, dict) and "facts" not in body and replayed is True:
            return cls(None, None, None, None, None, replayed, Stamp.read(_object(body, "stamp")))
        return cls(
            passages=tuple(PassageTold.read(item) for item in _list(body, "passages")),
            facts=tuple(FactTold.read(item) for item in _list(body, "facts")),
            names=tuple(_strings(body, "names")),
            withdrawn=tuple(_strings(body, "withdrawn")),
            losses=tuple(LossTold.read(item) for item in _list(body, "losses")),
            replayed=replayed,
            stamp=Stamp.read(_object(body, "stamp")),
        )


# --- Look-ups -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Witness:
    """The world's record that a URL returned a document on a day, by some product it does not name."""

    event: str
    audience: str
    url_requested: str
    url_final: str | None
    retrieved_on: date
    document: str
    chars_read: int | None
    chars_total: int | None
    etag: str | None
    last_modified: datetime | None
    published_at: datetime | None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "Witness":
        return cls(
            event=_str(body, "event"),
            audience=_str(body, "audience"),
            url_requested=_str(body, "url_requested"),
            url_final=_str(body, "url_final", nullable=True),
            retrieved_on=_day(_str(body, "retrieved_on")),
            document=_str(body, "document"),
            chars_read=_int(body, "chars_read", nullable=True),
            chars_total=_int(body, "chars_total", nullable=True),
            etag=_str(body, "etag", nullable=True),
            last_modified=_time(_str(body, "last_modified", nullable=True)),
            published_at=_time(_str(body, "published_at", nullable=True)),
        )


@dataclass(frozen=True)
class MyFetch:
    """One of this product's own fetch requests, with its exact time, and its witness: written with the request when
    it read the page, and none when it did not."""

    request: str
    url_requested: str
    url_final: str | None
    retrieved_at: datetime
    outcome: str
    document: str | None
    witness: str | None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "MyFetch":
        return cls(
            request=_str(body, "request"),
            url_requested=_str(body, "url_requested"),
            url_final=_str(body, "url_final", nullable=True),
            retrieved_at=_instant(_str(body, "retrieved_at")),
            outcome=_str(body, "outcome"),
            document=_str(body, "document", nullable=True),
            witness=_str(body, "witness", nullable=True),
        )


@dataclass(frozen=True)
class UrlSeen:
    """Q1. Both lists empty means the URL was never seen: a reading, not a failure."""

    witnesses: list[Witness]
    mine: list[MyFetch]
    stamp: Stamp


@dataclass(frozen=True)
class SeenSearch:
    """One of this product's searches, as it was told. A value whose text was erased is None and named in
    ``erased``, so an erased error never reads as a search that did not fail."""

    event: str
    reader: str
    provider: str | None
    query: str | None
    scope: dict[str, Any] | None
    retrieved_at: datetime
    duration_ms: int | None
    result_count: int
    error: str | None
    degradation: dict[str, Any] | None
    results: list[SearchResult]
    erased: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, body: dict[str, Any]) -> "SeenSearch":
        return cls(
            event=_str(body, "event"),
            reader=_str(body, "reader"),
            provider=_str(body, "provider", nullable=True),
            query=_str(body, "query", nullable=True),
            scope=_object(body, "scope", nullable=True),
            retrieved_at=_instant(_str(body, "retrieved_at")),
            duration_ms=_int(body, "duration_ms", nullable=True),
            result_count=_int(body, "result_count"),
            error=_str(body, "error", nullable=True),
            degradation=_object(body, "degradation", nullable=True),
            results=[SearchResult.read(result) for result in _list(body, "results")],
            erased=_strings(body, "erased"),
        )


@dataclass(frozen=True)
class SearchesSeen:
    """Q2. An empty list means this product never ran this search."""

    searches: list[SeenSearch]
    stamp: Stamp


@dataclass(frozen=True)
class KeptDocument:
    """A kept page's text, or the range of it asked for, in characters."""

    document: str
    length: int
    start: int
    end: int
    text: str
    mime_type: str | None
    stamp: Stamp


# --- Curation ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CurationTerm:
    """A curated term the files declare: its ``sort`` (``relation``, ``role``, ``kind``, ``scheme`` or ``mapping``), its
    name, and the SHA-256, in hex, of its meaning line (a mapping's: of its file). The meaning line itself is never
    sent. A scheme takes the two flags and the kinds it identifies as ``subject``; a relation takes the kinds of its
    ``subject`` and ``object`` and the relations it allows as ``qualifiers``."""

    sort: str
    name: str
    digest: str
    names_one: bool = False
    one_each: bool = False
    subject: tuple[str, ...] = ()
    object: tuple[str, ...] = ()
    qualifiers: tuple[str, ...] = ()

    def wire(self) -> dict[str, Any]:
        return {
            "sort": self.sort,
            "name": self.name,
            "digest": self.digest,
            "names_one": self.names_one,
            "one_each": self.one_each,
            "subject": list(self.subject),
            "object": list(self.object),
            "qualifiers": list(self.qualifiers),
        }


@dataclass(frozen=True)
class CurationToken:
    """A source's token in a curated token scheme, mapped to the ``role`` or ``kind`` ``maps_to`` names as
    ``(sort, name)``, or to none when it is known and not yet mapped. ``display_name`` is the source's own word for
    the token and the language it is in, ``(name, lang)`` (contract 1.7): shown in its place, never matched. A load is
    whole for names, so a token sent with none has none."""

    scheme: str
    token: str
    maps_to: tuple[str, str] | None = None
    display_name: tuple[str, str] | None = None

    def wire(self) -> dict[str, Any]:
        body: dict[str, Any] = {"scheme": self.scheme, "token": self.token, "maps_to": None, "display_name": None}
        if self.maps_to is not None:
            body["maps_to"] = {"sort": self.maps_to[0], "name": self.maps_to[1]}
        if self.display_name is not None:
            body["display_name"] = {"name": self.display_name[0], "lang": self.display_name[1]}
        return body


@dataclass(frozen=True)
class CurationEntry:
    """An entry of the kinds' structure (contract 1.7): ``kind`` lies within ``within``, or the two kinds of
    ``disjoint`` are never both of one thing. Exactly one form. A load is whole for the structure, so an entry in
    force that a load does not send is withdrawn."""

    kind: str | None = None
    within: str | None = None
    disjoint: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        if (self.disjoint is None) == (self.kind is None or self.within is None) or (self.kind is None) != (
            self.within is None
        ):
            raise ValueError("an entry is a kind within another, or two kinds disjoint, exactly one")

    def wire(self) -> dict[str, Any]:
        if self.disjoint is not None:
            return {"disjoint": list(self.disjoint)}
        return {"kind": self.kind, "within": self.within}

    @classmethod
    def read(cls, body: dict[str, Any]) -> "CurationEntry":
        if "disjoint" in body:
            pair = _list(body, "disjoint")
            if len(pair) != 2 or not all(isinstance(kind, str) for kind in pair):
                raise Misshapen("'disjoint' is two kinds")
            return cls(disjoint=(pair[0], pair[1]))
        return cls(kind=_str(body, "kind"), within=_str(body, "within"))


@dataclass(frozen=True)
class CurationChange:
    """One term or token a load wrote: a term by ``sort`` and ``name``, a token by ``scheme`` and ``token`` (and the
    ``maps_to`` and ``display_name`` the load gave it, where it gave them)."""

    sort: str | None = None
    name: str | None = None
    scheme: str | None = None
    token: str | None = None
    maps_to: tuple[str, str] | None = None
    display_name: tuple[str, str] | None = None

    @classmethod
    def read(cls, body: dict[str, Any]) -> "CurationChange":
        target = _object(body, "maps_to", nullable=True) if "maps_to" in body else None
        named = _object(body, "display_name", nullable=True) if "display_name" in body else None
        return cls(
            sort=_str(body, "sort", nullable=True, optional=True),
            name=_str(body, "name", nullable=True, optional=True),
            scheme=_str(body, "scheme", nullable=True, optional=True),
            token=_str(body, "token", nullable=True, optional=True),
            maps_to=None if target is None else (_str(target, "sort"), _str(target, "name")),
            display_name=None if named is None else (_str(named, "name"), _str(named, "lang")),
        )


@dataclass(frozen=True)
class CurationLoaded:
    """What a curation load did. ``unchanged`` is true when the files held nothing the vocabulary in force did not:
    nothing was written and ``reader`` is None. Otherwise ``statements`` were appended, read by ``reader``."""

    unchanged: bool
    digest: str
    reader: str | None
    statements: int
    declared: tuple[CurationChange, ...]
    changed: tuple[CurationChange, ...]
    withdrawn: tuple[CurationChange, ...]
    terms_unchanged: int
    claimed: tuple[CurationChange, ...]
    mapped: tuple[CurationChange, ...]
    remapped: tuple[CurationChange, ...]
    unmapped: tuple[CurationChange, ...]
    named: tuple[CurationChange, ...]
    renamed: tuple[CurationChange, ...]
    unnamed: tuple[CurationChange, ...]
    tokens_unchanged: int
    structure_declared: tuple[CurationEntry, ...]
    structure_withdrawn: tuple[CurationEntry, ...]
    structure_unchanged: int
    stamp: Stamp

    @classmethod
    def read(cls, body: dict[str, Any]) -> "CurationLoaded":
        terms = _object(body, "terms")
        tokens = _object(body, "tokens")
        structure = _object(body, "structure")

        def changes(parent: dict[str, Any], name: str) -> tuple[CurationChange, ...]:
            return tuple(CurationChange.read(item) for item in _list(parent, name))

        return cls(
            unchanged=_bool(body, "unchanged"),
            digest=_str(body, "digest"),
            reader=_str(body, "reader", nullable=True),
            statements=_int(body, "statements"),
            declared=changes(terms, "declared"),
            changed=changes(terms, "changed"),
            withdrawn=changes(terms, "withdrawn"),
            terms_unchanged=_int(terms, "unchanged"),
            claimed=changes(tokens, "claimed"),
            mapped=changes(tokens, "mapped"),
            remapped=changes(tokens, "remapped"),
            unmapped=changes(tokens, "unmapped"),
            named=changes(tokens, "named"),
            renamed=changes(tokens, "renamed"),
            unnamed=changes(tokens, "unnamed"),
            tokens_unchanged=_int(tokens, "unchanged"),
            structure_declared=tuple(CurationEntry.read(item) for item in _list(structure, "declared")),
            structure_withdrawn=tuple(CurationEntry.read(item) for item in _list(structure, "withdrawn")),
            structure_unchanged=_int(structure, "unchanged"),
            stamp=Stamp.read(_object(body, "stamp")),
        )
