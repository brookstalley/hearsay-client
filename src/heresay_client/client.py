"""The Heresay client: the startup handshake, typed tells and look-ups, and capped retries (`api-contract.md`).

Open it with :meth:`HeresayClient.connect`, or as an async context manager, which calls it. The handshake fails at
startup, before any data call, when the service does not serve this client's contract major, serves it at an older
minor, or belongs to another environment than the one the client was configured for (handoff #5, #4).

A failure is raised, never turned into an empty answer: a timeout, an unreachable service or a 5xx means there is
no stored result, not that the store holds nothing. Every failure is a :class:`HeresayError`, an answer whose body
does not match the contract included (``unexpected_response``), so a caller catches that one type and nothing that
could hide its own bugs. A service that does not answer fails the call at once, so a
caller looking up before a fetch carries on without reuse rather than waiting out retries; a tell that fails is the
caller's to queue.
"""

import asyncio
import logging
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self, TypeVar
from urllib.parse import quote

import httpx

from heresay_client.lookup import LookedUp, Lookup
from heresay_client.reached import ReadingReached
from heresay_client.said import SaidPage
from heresay_client.types import (
    AboutTold,
    CurationEntry,
    CurationLoaded,
    CurationTerm,
    CurationToken,
    Fetch,
    FetchTold,
    FormalTold,
    Handshake,
    KeptDocument,
    Misshapen,
    MyFetch,
    PartsHeld,
    PartTold,
    Reader,
    ReaderRelay,
    ReaderStatement,
    RelationDeclared,
    Relations,
    Search,
    SearchesSeen,
    SearchTold,
    SeenSearch,
    Segment,
    ServedContract,
    Stamp,
    StatementsTold,
    UrlSeen,
    Utterance,
    UtteranceTold,
    Witness,
    Witnessed,
    WitnessedTold,
    _bool,
    _int,
    _list,
    _object,
    _str,
)

log = logging.getLogger(__name__)

T = TypeVar("T")

#: The header a destructive call states the preview digest it may act on in.
EXPECT_PREVIEW_HEADER = "Heresay-Expect-Preview"
#: The contract version this client is built against. It is sent on every call but the handshake.
CONTRACT_VERSION = "1.9"
#: The contract version the calls of a document told in parts state, each for itself: ``tell_part``, ``part_held``,
#: and a ``tell_fetch`` naming a root. Every other call states :data:`CONTRACT_VERSION`, so nothing else a caller sends
#: changes, and a service serving no 1.34 is refused only these.
PARTS_CONTRACT = "1.34"
#: The contract version of the claims flow, stated by each call that uses it: a tell carrying a ``run``,
#: ``lookup_said`` and ``reading_reached``. A tell without a run states :data:`CONTRACT_VERSION` as before, and a
#: service serving no 1.42 is refused only these.
CLAIMS_CONTRACT = "1.42"
#: The contract version of a formal reading, stated by ``tell_formal`` and by a ``tell_fetch`` whose fetch says when
#: its page was published as written. Every other call states what it did, and a service serving no 1.48 is refused
#: only these.
FORMAL_CONTRACT = "1.48"
#: The contract version of an ask, stated by ``ask``: the first ask is served from 1.48, experimental.
ASK_CONTRACT = "1.48"
#: How long past an ask's deadline the client waits for its answer: the service answers by the deadline, and this
#: allows for the network and the service's own work after it.
ASK_GRACE_S = 2.0

CONTRACT_HEADER = "Heresay-Contract"
IDEMPOTENCY_HEADER = "Idempotency-Key"

_VERSION = re.compile(r"(\d+)\.(\d+)")

#: A path variable in a route the catalogue gives, such as ``{document}``.
_PATH_VARIABLE = re.compile(r"\{([a-z_]+)\}")

#: Transport failures httpx raises before a request leaves this machine: nothing of that attempt reached the service.
_BEFORE_SENDING = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)


class HeresayError(Exception):
    """A call failed. ``code`` is the contract's error code, or ``unreachable`` when no answer came back.

    :ivar status: the HTTP status, or None when no answer came back
    :ivar retryable: whether the contract says the call may be tried again
    :ivar request_id: the id the service gave the call, for its operator's logs
    :ivar errors: each failing field's path and code
    :ivar reached: whether any attempt of the call may have reached the service, so the service may have acted on it.
        False only when nothing of the call left this machine: the client refused it before sending (a path parameter
        it cannot send, a key the operation does not take, an operation the catalogue does not list for this key), or
        every attempt failed before its request was sent (no connection could be made). So a caller can say nothing
        was sent. True when unsure, since claiming nothing was sent is the claim that misleads
    :ivar timed_out: whether the last attempt passed the client's timeout, at any step: connecting, sending or waiting
        for the answer (with ``reached`` True, it is the answer that did not come in time)
    :ivar problem: the service's problem object as it came, for a refusal the service answered; None otherwise
    :ivar retry_after: the seconds the answer's ``Retry-After`` header asked the caller to wait before sending the call
        again; None when the answer named none (or no answer came). The client's own retries already wait at least this
        long; a caller that makes no retries of its own (``RetryPolicy(waits=())``) reads it here
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int | None = None,
        error_class: str | None = None,
        retryable: bool = False,
        request_id: str | None = None,
        errors: list[tuple[str, str]] | None = None,
        reached: bool = True,
        timed_out: bool = False,
        problem: dict[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.status = status
        self.error_class = error_class
        self.retryable = retryable
        self.request_id = request_id
        self.errors = errors or []
        self.reached = reached
        self.timed_out = timed_out
        self.problem = problem
        self.retry_after = retry_after


class ContractMismatchError(HeresayError):
    """The service cannot serve this client: another environment, or no contract version this client can use.

    :ivar client_contract: the version this client states (``CONTRACT_VERSION``)
    :ivar served: every version the service's handshake lists
    :ivar served_newest: the newest the service serves of this client's major, or None when it serves none of it. A
        service serving an older minor than the client's is one the client cannot use until it serves that minor: a
        consumer keeps the earlier client until then (``CHANGELOG.md``)
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        client_contract: str | None = None,
        served: tuple[str, ...] = (),
        served_newest: str | None = None,
        **rest: Any,
    ) -> None:
        super().__init__(code, message, **rest)
        self.client_contract = client_contract
        self.served = served
        self.served_newest = served_newest


class AnswerNotKeptError(HeresayError):
    """An ask's key replayed with no answer: the service kept none under it. Its first request failed after the ask
    was recorded, or answered after the time it was due by, so the service answered this retry with the key's replay
    and no facts (``{"replayed": true, "stamp": ...}``). Nothing here is an answer: ask again under a new key (a new
    call of :meth:`HeresayClient.ask`), which may answer from what the first stored.

    ``code`` is ``answer_not_kept``, ``reached`` True, ``retryable`` False (not under the same key) and ``problem``
    None, since the service answered 200; ``stamp`` is the replay's stamp as sent.
    """

    def __init__(self, stamp: dict[str, Any] | None, *, request_id: str | None = None) -> None:
        super().__init__(
            "answer_not_kept",
            "the service kept no answer under this ask's key: ask again with a new key",
            status=200,
            request_id=request_id,
        )
        self.stamp = stamp


@dataclass(frozen=True)
class RetryPolicy:
    """How a failed idempotent call is tried again: one wait before each retry, so ``waits`` also caps their
    number. Each wait is stretched by up to ``jitter`` of itself, and is never shorter than a ``Retry-After``."""

    waits: tuple[float, ...] = (0.2, 1.0, 5.0)
    jitter: float = 0.25


def _version(text: str) -> tuple[int, int]:
    matched = _VERSION.fullmatch(text)
    if matched is None:
        # Misshapen, a ValueError: a served version that does not parse is an answer that does not match the contract.
        raise Misshapen(f"{text!r} is not a MAJOR.MINOR contract version")
    return int(matched[1]), int(matched[2])


def check_handshake(handshake: Handshake, *, contract: str, environment: str) -> ServedContract:
    """The served contract this client will use, or why it cannot use any.

    :raises ContractMismatchError: the service is not Heresay, is in another environment, does not serve the
        client's major, or serves it at a minor older than the client's
    """
    served = tuple(each.version for each in handshake.contracts)
    if handshake.service != "heresay":
        raise ContractMismatchError(
            "contract_unsupported",
            f"the service is {handshake.service!r}, not heresay",
            client_contract=contract,
            served=served,
        )
    if handshake.environment != environment:
        raise ContractMismatchError(
            "contract_unsupported",
            f"the service is in environment {handshake.environment!r}, and this client was configured for "
            f"{environment!r}",
            client_contract=contract,
            served=served,
        )
    major, minor = _version(contract)
    same_major = [each for each in handshake.contracts if _version(each.version)[0] == major]
    offered = ", ".join(served) or "nothing"
    if not same_major:
        raise ContractMismatchError(
            "contract_unsupported",
            f"the service serves {offered}, and this client is built for {contract}",
            client_contract=contract,
            served=served,
        )
    newest = max(same_major, key=lambda each: _version(each.version)[1])
    if _version(newest.version)[1] < minor:
        raise ContractMismatchError(
            "contract_unsupported",
            f"the service serves {newest.version}, older than this client's {contract}: keep the earlier client until "
            f"the service serves {contract}",
            client_contract=contract,
            served=served,
            served_newest=newest.version,
        )
    if newest.status == "deprecated":
        log.warning("Heresay contract %s is deprecated, sunset %s", newest.version, newest.sunset)
    return newest


def _problem(response: httpx.Response) -> HeresayError:
    """The error a failed response carries, read as the contract's problem object where it is one. A problem object
    whose fields are of the wrong type is ``unexpected_response`` too, retryable only as a gateway failure is: a
    ``retryable`` that is not a boolean is never read as one."""
    try:
        body = response.json()
    except ValueError:
        body = None
    gateway = response.status_code in (502, 503, 504)
    asked = _asked_wait(response)
    if not isinstance(body, dict) or "code" not in body:
        # Not the service's answer, such as a proxy's page. A gateway failure may pass; anything else is not ours.
        return HeresayError(
            "unexpected_response",
            f"HTTP {response.status_code} without a problem object",
            status=response.status_code,
            retryable=gateway,
            request_id=response.headers.get("request-id"),
            retry_after=asked,
        )
    try:
        return HeresayError(
            _str(body, "code"),
            _str(body, "title", nullable=True, optional=True) or "",
            status=response.status_code,
            error_class=_str(body, "class", nullable=True, optional=True),
            retryable=_bool(body, "retryable", optional=True, default=False),
            request_id=_str(body, "request_id", nullable=True, optional=True),
            errors=[(_str(error, "path"), _str(error, "code")) for error in _list(body, "errors", optional=True)],
            problem=body,
            retry_after=asked,
        )
    except Misshapen as error:
        return HeresayError(
            "unexpected_response",
            f"HTTP {response.status_code} with a problem object that does not match the contract ({error})",
            status=response.status_code,
            retryable=gateway,
            request_id=response.headers.get("request-id"),
            retry_after=asked,
        )


@dataclass(frozen=True)
class _Answer:
    """A successful call's parsed body, with what an error about it must carry for the service's operator."""

    body: dict[str, Any]
    status: int
    request_id: str | None


def _shaped(what: str, answer: _Answer, read: Callable[[dict[str, Any]], T]) -> T:
    """``read(body)``, which builds a call's answer from its body, with a body of the wrong shape raised as
    ``unexpected_response``: a missing field, a field of the wrong type or a value that does not parse. The error
    carries the call's status and request id, so the service's log line for it can be found. Only the readers'
    :class:`Misshapen` is caught, so a bug in the client's own code surfaces as itself, never as the service's.

    :raises HeresayError: ``unexpected_response``
    """
    try:
        return read(answer.body)
    except Misshapen as error:
        raise HeresayError(
            "unexpected_response",
            f"the answer to {what} does not match the contract ({error})",
            status=answer.status,
            request_id=answer.request_id,
        ) from error


def _told_id(body: dict[str, Any], name: str) -> str | None:
    """A tell's id, which a replay whose first answer was cleared after 30 days does not carry. Any other answer
    without it does not match the contract, and fails as ``unexpected_response``."""
    if isinstance(body, dict) and name not in body and body.get("replayed") is True:
        return None
    value: str = _str(body, name)
    return value


def fresh_idempotency_key() -> str:
    """A fresh ``Idempotency-Key``, a random UUID: what the client sends a write by key when its caller gives none."""
    return str(uuid.uuid4())


def _retry_after(response: httpx.Response) -> float:
    asked = _asked_wait(response)
    return 0.0 if asked is None else asked


def _asked_wait(response: httpx.Response) -> float | None:
    """The seconds an answer's ``Retry-After`` asks for, or None when it names none in seconds."""
    value = response.headers.get("retry-after")
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None


class HeresayClient:
    """Typed calls to one Heresay service, as one product (the key names it).

    :param base_url: the service's address
    :param key: the bearer the client presents: a product's key, a personal token, or a function called for each
        request, and again for each retry of one, that gives one (the admin's assertion of a signed-in person, which
        the service accepts once)
    :param environment: the environment this client is configured for; a service in another one is refused
    :param http: an HTTP client to call through; one is made, and closed with this client, when none is given
    :param retry: how failed idempotent calls are tried again
    :param timeout: seconds before a call with no answer fails, sent with every call, whichever HTTP client is used
    :param sleep: how the client waits between retries
    :param jitter_draw: a number in [0, 1) for each retry, which scales the policy's ``jitter``; a random draw unless
        given
    :param idempotency_keys: makes the key a write by key is sent when its caller gives none; a random UUID unless
        given
    """

    def __init__(
        self,
        base_url: str,
        key: str | Callable[[], str],
        *,
        environment: str,
        http: httpx.AsyncClient | None = None,
        retry: RetryPolicy | None = None,
        timeout: float = 10.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter_draw: Callable[[], float] = random.random,
        idempotency_keys: Callable[[], str] = fresh_idempotency_key,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._owns_http = http is None
        self._http = http if http is not None else httpx.AsyncClient()
        self._timeout = timeout
        self._base_url = base_url.rstrip("/")
        self._bearer: Callable[[], str] = key if callable(key) else (lambda: key)
        self._environment = environment
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._jitter_draw = jitter_draw
        self._idempotency_keys = idempotency_keys
        self._monotonic = monotonic
        self.handshake: Handshake | None = None
        # Each operation's catalogue entry, read once: where it is served and how a retry of it is answered.
        self._catalogued: dict[str, _Route] = {}

    async def __aenter__(self) -> Self:
        try:
            await self.connect()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def connect(self) -> Handshake:
        """Call the handshake and check it. Every data call needs it first.

        :raises ContractMismatchError: the service cannot serve this client
        :raises HeresayError: the handshake itself failed
        """
        answer = await self._request("GET", "/contract", contract=False)
        handshake = _shaped("GET /contract", answer, Handshake.read)
        _shaped(
            "GET /contract",
            answer,
            lambda body: check_handshake(handshake, contract=CONTRACT_VERSION, environment=self._environment),
        )
        self.handshake = handshake
        return handshake

    # --- Readers ---------------------------------------------------------------------------------------------------

    async def register_reader(self, kind: str, name: str, version: str) -> Reader:
        """Register a reader at a version, or get the one already registered."""
        answer = await self._request("POST", "/readers", json={"kind": kind, "name": name, "version": version})
        return _shaped(
            "POST /readers",
            answer,
            lambda body: Reader(_str(body, "reader"), _bool(body, "created"), Stamp.read(_object(body, "stamp"))),
        )

    # --- Relations -------------------------------------------------------------------------------------------------

    async def declare_relation(
        self, name: str, means: str, *, subject: str, object: str, object_schemes: Sequence[str] = ()
    ) -> RelationDeclared:
        """Declare a relation this product uses, once: its name, a one-line meaning, the kind of its subject
        (``utterance`` or ``entity``) and of its object (``entity`` or ``value``), and the identifier schemes an entity
        object may be given by. Declaring the same body again returns it; a changed body under a used name is
        ``relation_conflict``, since a changed meaning is a new name."""
        body = {
            "name": name,
            "means": means,
            "subject": subject,
            "object": object,
            "object_schemes": list(object_schemes),
        }
        answer = await self._request("POST", "/relations", json=body)
        return _shaped(
            "POST /relations",
            answer,
            lambda body: RelationDeclared(
                _str(body, "relation"), _bool(body, "created"), Stamp.read(_object(body, "stamp"))
            ),
        )

    async def relations(self, *, min_store_state: int | None = None, on_behind: str | None = None) -> Relations:
        """The curated relations and this product's own declared ones."""
        given = (("min_store_state", min_store_state), ("on_behind", on_behind))
        params = {name: value for name, value in given if value is not None}
        answer = await self._request("GET", "/relations", params=params)
        return _shaped("GET /relations", answer, Relations.read)

    # --- Curation --------------------------------------------------------------------------------------------------

    async def load_curation(
        self,
        digest: str,
        terms: Sequence[CurationTerm],
        tokens: Sequence[CurationToken] = (),
        structure: Sequence[CurationEntry] = (),
    ) -> CurationLoaded:
        """Load the curation files' vocabulary (operator key only): every term, token and entry of the kinds' structure
        the files declare, each meaning line as its SHA-256, and ``digest``, the files' own (``sha256:`` and 64 hex
        digits), which the loader's reader takes as its version. What the files no longer hold is withdrawn, a token's
        display name and a structure entry included, so a load is the whole of the curation. A load changing nothing
        writes nothing and answers ``unchanged``; the call is idempotent, so a retry is safe."""
        body = {
            "digest": digest,
            "terms": [term.wire() for term in terms],
            "tokens": [token.wire() for token in tokens],
            "structure": [entry.wire() for entry in structure],
        }
        answer = await self._request("POST", "/curation/load", json=body)
        return _shaped("POST /curation/load", answer, CurationLoaded.read)

    # --- Utterances ------------------------------------------------------------------------------------------------

    async def tell_utterance(self, utterance: Utterance, *, idempotency_key: str | None = None) -> UtteranceTold:
        """Keep one aired segment with this product's own statements about it. Pass the segment's own stable id as
        ``idempotency_key``, so a backfill or a retry stores nothing twice."""
        stating = None if utterance.run is None else self._stating(CLAIMS_CONTRACT)
        answer = await self._tell("/tell/utterance", utterance.wire(), idempotency_key, stating=stating)
        return _shaped(
            "POST /tell/utterance",
            answer,
            lambda body: UtteranceTold(
                utterance=_told_id(body, "utterance"),
                document=_str(body, "document", nullable=True, optional=True),
                about=tuple(AboutTold.read(item) for item in _list(body, "about", optional=True)),
                replayed=_bool(body, "replayed", optional=True, default=False),
                stamp=Stamp.read(_object(body, "stamp")),
            ),
        )

    # --- Tells -----------------------------------------------------------------------------------------------------

    async def tell_fetch(self, fetch: Fetch, *, idempotency_key: str | None = None, root: bool = False) -> FetchTold:
        """Keep a fetch. A retry, by this client or a caller passing the same key, stores nothing again.

        :param root: the fetch's ``document.sha256`` names the root of a document this product told in parts
            (:meth:`tell_part`), which the service makes the document from: the call states :data:`PARTS_CONTRACT`,
            the minor that names a root
        :raises ContractMismatchError: ``root``, and the service serves no :data:`PARTS_CONTRACT`; or the fetch has a
            ``run``, and the service serves no :data:`CLAIMS_CONTRACT`; or it has ``published``, and the service
            serves no :data:`FORMAL_CONTRACT`; nothing is sent
        :raises ValueError: ``root``, and the fetch's document is not named by ``sha256`` alone
        """
        stating = None if fetch.run is None else self._stating(CLAIMS_CONTRACT)
        if fetch.published is not None:
            # The latest minor any of its fields needs: the published time's is later than a run's and a root's.
            stating = self._stating(FORMAL_CONTRACT)
        if root:
            if fetch.document is None or fetch.document.sha256 is None or fetch.document.text is not None:
                raise ValueError("a fetch naming a root gives its document's sha256 alone")
            # A run's minor is later than a root's, so a fetch with both states the run's.
            stating = stating or self._stating(PARTS_CONTRACT)
        answer = await self._tell("/tell/fetch", fetch.wire(), idempotency_key, stating=stating)
        return _shaped(
            "POST /tell/fetch",
            answer,
            lambda body: FetchTold(
                request=_told_id(body, "request"),
                document=_str(body, "document", nullable=True, optional=True),
                document_new=_bool(body, "document_new", nullable=True, optional=True),
                replayed=_bool(body, "replayed", optional=True, default=False),
                stamp=Stamp.read(_object(body, "stamp")),
            ),
        )

    async def tell_search(self, search: Search, *, idempotency_key: str | None = None) -> SearchTold:
        """Keep a search with its results, including none. A search with a ``run`` states :data:`CLAIMS_CONTRACT`.

        :raises ContractMismatchError: the search has a ``run``, and the service serves no 1.42; nothing is sent
        """
        stating = None if search.run is None else self._stating(CLAIMS_CONTRACT)
        answer = await self._tell("/tell/search", search.wire(), idempotency_key, stating=stating)
        return _shaped(
            "POST /tell/search",
            answer,
            lambda body: SearchTold(
                _told_id(body, "event"),
                _bool(body, "replayed", optional=True, default=False),
                Stamp.read(_object(body, "stamp")),
            ),
        )

    async def tell_witnessed(
        self, statements: Sequence[Witnessed], *, reader: str, idempotency_key: str | None = None
    ) -> WitnessedTold:
        """Keep this product's own witnessed statements, 1 to 200, each using one of its declared relations: all of
        them, or none when one is refused. A retry with the same key stores nothing again."""
        body = {"reader": reader, "statements": [statement.wire() for statement in statements]}
        answer = await self._tell("/tell/witnessed", body, idempotency_key)
        return _shaped("POST /tell/witnessed", answer, WitnessedTold.read)

    async def tell_statements(
        self,
        statements: Sequence[ReaderStatement | ReaderRelay],
        *,
        reader: str,
        source_event: str,
        document: str,
        idempotency_key: str | None = None,
    ) -> StatementsTold:
        """Keep statements one of this product's readers read from one kept document, 1 to 200: all of them, or none
        when one is refused. ``source_event`` is the document's fetch witness (``st_…``) and ``document`` its
        ``doc_…`` id. An importer reader needs an operator's key. A retry with the same key stores nothing again.
        A relay names the statement it reports by its index in ``statements`` (contract 1.4). An aired line is read
        with ``source_event`` its world utterance (``st_…``), in the speaker's voice (:class:`SpeakerClaimant`,
        contract 1.5)."""
        return await self.tell_statement_bodies(
            [statement.wire() for statement in statements],
            reader=reader,
            source_event=source_event,
            document=document,
            idempotency_key=idempotency_key,
        )

    async def tell_statement_bodies(
        self,
        statements: Sequence[Mapping[str, Any]],
        *,
        reader: str,
        source_event: str,
        document: str,
        idempotency_key: str | None = None,
    ) -> StatementsTold:
        """:meth:`tell_statements` for statements already in the contract's wire form, each the body
        ``ReaderStatement.wire()`` gives, sent as given: for a reader that builds the wire form itself, such as a
        mapping's interpreter. Nothing is checked here that the service does not check again."""
        body = {
            "reader": reader,
            "source_event": source_event,
            "document": document,
            "statements": [dict(statement) for statement in statements],
        }
        answer = await self._tell("/tell/statements", body, idempotency_key)
        return _shaped("POST /tell/statements", answer, StatementsTold.read)

    async def tell_formal(
        self,
        facts: Sequence[Mapping[str, Any]],
        *,
        reader: str,
        source_event: str,
        document: str,
        audience: str = "world",
        resolvers: Sequence[str] = (),
        replaces: str | None = None,
        idempotency_key: str | None = None,
    ) -> FormalTold:
        """Keep one reader version's formal reading of one kept document (contract 1.48): its facts, 1 to 500, each
        as ``docs/formal/FORMAT.md`` gives one and signed by the reader's version, which is its signature. The service
        keeps them as passages and formal versions, and the facts as told beside them, all or none, and answers
        every loss (:class:`LossTold`). ``resolvers`` are this product's reader versions that chose a name the facts
        hold; ``replaces`` a reader version whose formal versions of the document this reading replaces. A retry with
        the same key stores nothing again, and the same reading told again stores nothing new.

        :raises ContractMismatchError: the service serves no :data:`FORMAL_CONTRACT`; nothing is sent
        """
        stating = self._stating(FORMAL_CONTRACT)
        body: dict[str, Any] = {
            "reader": reader,
            "source_event": source_event,
            "document": document,
            "audience": audience,
            "facts": [dict(fact) for fact in facts],
        }
        if resolvers:
            body["resolvers"] = list(resolvers)
        if replaces is not None:
            body["replaces"] = replaces
        answer = await self._tell("/tell/formal", body, idempotency_key, stating=stating)
        return _shaped("POST /tell/formal", answer, FormalTold.read)

    async def _tell(
        self, path: str, body: dict[str, Any], idempotency_key: str | None, *, stating: str | None = None
    ) -> _Answer:
        # One key for every attempt, so a retry after a lost answer is replayed rather than written twice.
        key = idempotency_key or self._idempotency_keys()
        return await self._request("POST", path, json=body, headers={IDEMPOTENCY_HEADER: key}, stating=stating)

    # --- A document in parts (contract 1.34) -------------------------------------------------------------------

    async def tell_part(self, segments: Sequence[Segment]) -> PartTold:
        """Keep one part of a document told in parts: its segments in order, its own text and the children it holds,
        each child told before it. A part of text alone is a leaf. Telling a part again changes nothing, so a retry,
        or a send stopped part way and resumed, keeps nothing twice; the answer's address is the service's own hash of
        the text the part stands for, for the caller to compare with its own.

        :raises ContractMismatchError: the service serves no :data:`PARTS_CONTRACT`; nothing is sent
        """
        stating = self._stating(PARTS_CONTRACT)
        body = {"segments": [segment.wire() for segment in segments]}
        answer = await self._request("POST", "/tell/part", json=body, stating=stating)
        return _shaped("POST /tell/part", answer, PartTold.read)

    async def part_held(
        self, addresses: Sequence[str], *, min_store_state: int | None = None, on_behind: str | None = None
    ) -> PartsHeld:
        """Which of up to 100 part addresses this product told and the service still holds: asked before telling
        them, so a resumed send tells only the rest. A part another product told is not held for this one.

        :raises ContractMismatchError: the service serves no :data:`PARTS_CONTRACT`; nothing is sent
        """
        stating = self._stating(PARTS_CONTRACT)
        body = _read({"addresses": list(addresses)}, None, min_store_state, on_behind)
        answer = await self._request("POST", "/part/held", json=body, stating=stating)
        return _shaped("POST /part/held", answer, PartsHeld.read)

    # --- Who said it (contract 1.42) ------------------------------------------------------------------------------

    async def lookup_said(
        self,
        *,
        proposition: str | None = None,
        source_event: str | None = None,
        claimant_kind: str | None = None,
        claimant: str | None = None,
        reader: str | None = None,
        run: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        store_state: int | None = None,
        min_store_state: int | None = None,
    ) -> SaidPage:
        """Who said a proposition (``pr_``), or what was read from a told event (``st_`` of a fetch witness, a fetch
        request or an utterance), or both: the proposition's statements read from that event. A page of up to 200
        statements by position with the groups of its claimants; pass its ``next_cursor`` as ``cursor`` for the next.
        ``run`` narrows to what this product's run read: a run never told answers nothing.

        :raises ValueError: neither ``proposition`` nor ``source_event``; nothing is sent
        :raises ContractMismatchError: the service serves no :data:`CLAIMS_CONTRACT`; nothing is sent
        """
        if proposition is None and source_event is None:
            raise ValueError("lookup_said reads a proposition, a told event or both: name one")
        stating = self._stating(CLAIMS_CONTRACT)
        given = {
            "proposition": proposition,
            "source_event": source_event,
            "claimant_kind": claimant_kind,
            "claimant": claimant,
            "reader": reader,
            "run": run,
            "limit": limit,
            "cursor": cursor,
            "store_state": store_state,
            "min_store_state": min_store_state,
        }
        body = {name: value for name, value in given.items() if value is not None}
        answer = await self._request("POST", "/lookup/said", json=body, stating=stating)
        return _shaped("POST /lookup/said", answer, SaidPage.read)

    async def reading_reached(self, store_state: int, *, run: str | None = None) -> ReadingReached:
        """Whether Heresay has read everything this product told up to ``store_state``, the stamp's ``store_state`` of
        its last tell: poll until ``reached``, or until the caller's own deadline, then pin ``reached_through`` and say
        the read was incomplete. ``run`` narrows what is counted past ``reached_through`` to that run's units.

        :raises ContractMismatchError: the service serves no :data:`CLAIMS_CONTRACT`; nothing is sent
        :raises HeresayError: ``not_found`` at ``run``: this product told no fetch, search or utterance of the run by
            ``store_state``, so a mistyped run is never answered as reached
        """
        stating = self._stating(CLAIMS_CONTRACT)
        body: dict[str, Any] = {"store_state": store_state}
        if run is not None:
            body["run"] = run
        answer = await self._request("POST", "/reading/reached", json=body, stating=stating)
        return _shaped("POST /reading/reached", answer, ReadingReached.read)

    # --- An ask (contract 1.48, experimental) ----------------------------------------------------------------------

    async def ask(
        self,
        claim: str,
        facts: Sequence[Mapping[str, Any]],
        *,
        deadline_ms: int | None = None,
        run: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Ask whether the pages Heresay keeps support each fact of ``claim`` (``POST /ask/claim``): each fact
        ``{"words": ..., "names": [...]}``, the names it is about as they are written. The answer is the service's JSON
        as sent: for each fact the pages, sources and speakers that support and contradict it, with their evidence,
        and the pages looked at, the policy and whether a bound or the deadline cut it (``complete``).

        Every attempt shares one key, so a retry is answered as the first was and no judge is asked twice. A retry is
        made only while the ask's deadline, ``deadline_ms`` (the service's default, three seconds, where None) and
        :data:`ASK_GRACE_S` after it, allows it to be answered: one that could not be is not made, and the last
        refusal is raised. Each attempt is bounded by what is left of that time.

        :raises ContractMismatchError: the service serves no :data:`ASK_CONTRACT`; nothing is sent
        :raises HeresayError: refused: ``asks_turned_off`` or ``ask_policy_missing`` (search instead),
            ``ask_budget_spent`` (search instead; ``problem["context"]["returns_on"]`` says when the share is whole),
            or ``idempotency_in_flight`` (the first attempt under the key is still answering). A first pass that
            reached no judge is an answer, its pairs not judged ``judge_unavailable``.
        :raises AnswerNotKeptError: the key replayed with no answer kept under it (``answer_not_kept``): ask again
            with a new key
        """
        stating = self._stating(ASK_CONTRACT)
        body: dict[str, Any] = {"claim": claim, "facts": [dict(fact) for fact in facts]}
        if deadline_ms is not None:
            body["deadline_ms"] = deadline_ms
        if run is not None:
            body["run"] = run
        waited = (3_000 if deadline_ms is None else deadline_ms) / 1000 + ASK_GRACE_S
        key = idempotency_key or self._idempotency_keys()
        answer = await self._request(
            "POST",
            "/ask/claim",
            json=body,
            headers={IDEMPOTENCY_HEADER: key},
            stating=stating,
            until=self._monotonic() + waited,
        )
        if "facts" not in answer.body:
            raise AnswerNotKeptError(answer.body.get("stamp"), request_id=answer.request_id)
        return answer.body

    def _stating(self, version: str) -> str:
        """``version``, when the service's handshake serves it, for a call that states it rather than this client's
        :data:`CONTRACT_VERSION`.

        :raises ContractMismatchError: the service serves no minor of ``version``'s major as new as it; nothing is sent
        :raises RuntimeError: no handshake yet
        """
        if self.handshake is None:
            raise RuntimeError("call connect() first: the handshake checks the service before any data call")
        major, minor = _version(version)
        served = tuple(each.version for each in self.handshake.contracts)
        if not any(_version(each)[0] == major and _version(each)[1] >= minor for each in served):
            raise ContractMismatchError(
                "contract_unsupported",
                f"the service serves {', '.join(served) or 'nothing'}, and this call needs {version}",
                client_contract=version,
                served=served,
                reached=False,
            )
        return version

    # --- Look-ups --------------------------------------------------------------------------------------------------

    async def lookup_url(
        self, url: str, *, limit: int | None = None, min_store_state: int | None = None, on_behind: str | None = None
    ) -> UrlSeen:
        """Q1: the world's witnesses of ``url`` and this product's own fetches of it, newest first."""
        answer = await self._request("POST", "/lookup/url", json=_read({"url": url}, limit, min_store_state, on_behind))
        return _shaped(
            "POST /lookup/url",
            answer,
            lambda body: UrlSeen(
                witnesses=[Witness.read(witness) for witness in _list(body, "witnesses")],
                mine=[MyFetch.read(mine) for mine in _list(body, "mine")],
                stamp=Stamp.read(_object(body, "stamp")),
            ),
        )

    async def lookup(
        self,
        lookup: Lookup,
        *,
        limit: int | None = None,
        cursor: str | None = None,
        min_store_state: int | None = None,
        on_behind: str | None = None,
    ) -> LookedUp:
        """A structured query, answered under no policy (contract 1.3, experimental): from an entity or a typed
        identifier, along curated relations, the entities reached with the statements behind each. What comes back is
        what was said, never a verdict: read ``complete`` and ``cuts`` before treating the answers as all there are.

        A further page is the same look-up with the ``next_cursor`` the page before returned; the cursor pins the
        store state, and is refused (``cursor_invalid``) with another look-up or after ten minutes."""
        body = _read(lookup.wire(), limit, min_store_state, on_behind)
        if cursor is not None:
            body["cursor"] = cursor
        answer = await self._request("POST", "/lookup", json=body)
        return _shaped("POST /lookup", answer, LookedUp.read)

    async def lookup_search(
        self,
        provider: str,
        query: str,
        scope: Mapping[str, Any],
        *,
        limit: int | None = None,
        min_store_state: int | None = None,
        on_behind: str | None = None,
    ) -> SearchesSeen:
        """Q2: this product's searches with exactly this provider, query and scope, newest first."""
        answer = await self._request(
            "POST",
            "/lookup/search",
            json=_read({"provider": provider, "query": query, "scope": dict(scope)}, limit, min_store_state, on_behind),
        )
        return _shaped(
            "POST /lookup/search",
            answer,
            lambda body: SearchesSeen(
                [SeenSearch.read(seen) for seen in _list(body, "searches")], Stamp.read(_object(body, "stamp"))
            ),
        )

    async def document(
        self,
        document: str,
        *,
        start: int | None = None,
        end: int | None = None,
        min_store_state: int | None = None,
        on_behind: str | None = None,
    ) -> KeptDocument:
        """A kept page's text, or characters ``[start, end)`` of it.

        With no ``end``, the whole text from ``start``: from contract 1.6 the service answers a call with no ``end``
        one part at a time, at most 20,000 UTF-8 bytes, and says where it stopped with a cut whose ``continue`` reads
        on; this reads each part in turn until the answer is complete, so a caller gets the whole text as before. The
        stamp is the first part's: a kept document's text never changes.
        """
        given = (("start", start), ("end", end), ("min_store_state", min_store_state), ("on_behind", on_behind))
        params = {name: value for name, value in given if value is not None}
        first, cut = _shaped(
            "GET /documents/{id}", await self._request("GET", f"/documents/{document}", params=params), _part
        )
        texts, end_at = [first.text], first.end
        while cut is not None:
            onward = await self._request("GET", f"/documents/{document}", params={**params, **cut})
            part, cut = _shaped("GET /documents/{id}", onward, _part)
            texts.append(part.text)
            end_at = part.end
        return KeptDocument(
            document=first.document,
            length=first.length,
            start=first.start,
            end=end_at,
            text="".join(texts),
            mime_type=first.mime_type,
            stamp=first.stamp,
        )

    # --- Any operation ---------------------------------------------------------------------------------------------

    async def call(
        self,
        operation: str,
        params: Mapping[str, Any] | None = None,
        /,
        *,
        idempotency_key: str | None = None,
        expect_preview: str | None = None,
        stating: str | None = None,
        **keywords: Any,
    ) -> dict[str, Any]:
        """Call any operation the service serves to this key, by name, with its parameters as a mapping, as keywords,
        or both, and return its body as the service sent it: a result, or for a destructive operation that was
        proposed, the proposal (HTTP 202). The mapping takes any name, ``operation`` and ``idempotency_key`` among
        them. Where it is served is read from the catalogue (``operation.list`` at ``full``), once per operation. An
        operation idempotent by key is sent ``idempotency_key``, or a fresh one, the same on every retry; a call is
        tried again on a retryable answer only when it is a read or idempotent (by key or by content), so a write that
        is neither is sent once. A parameter of null is not sent in a query, where it would be sent as empty text.
        ``stating`` is the contract minor the call states in place of :data:`CONTRACT_VERSION` (``"1.14"`` for
        ``term.list`` to answer a scheme's ``sources``, ``rank`` and ``hub`` and a relation's ``flags``), so a call
        reaches the fields a newer minor added; the operation then answers as that minor promises. It is checked
        against the handshake before anything is sent, as each typed call's own minor is; no operation takes a
        parameter of that name, so it is never sent as one.

        :raises HeresayError: the service refused the call, with its problem object in ``problem``; or, the call not
            sent: ``unknown_operation`` for a name no operation has, with the service's problem object, whose
            ``errors[0].valid`` holds the nearest names; ``operation_not_allowed`` for an operation this key may not
            call; ``missing_path_parameter`` for a parameter its path names that is not given or is empty; and
            ``invalid_path_parameter`` for one that is ``.`` or ``..``, which a URL would not keep as its own segment;
            ``invalid_contract_version`` for a ``stating`` that is not ``MAJOR.MINOR``
        :raises ContractMismatchError: ``contract_unsupported`` when ``stating`` names a minor the service serves no
            minor as new as; nothing is sent
        """
        if stating is not None and _VERSION.fullmatch(stating) is None:
            # The caller's own argument, not the service's answer, so not Misshapen's unexpected_response.
            raise HeresayError(
                "invalid_contract_version", f"stating {stating!r} is not a MAJOR.MINOR contract version", reached=False
            )
        stated = None if stating is None else self._stating(stating)
        route = await self._route(operation)
        path = route.path
        sent = {**(params or {}), **keywords}
        for variable in _PATH_VARIABLE.findall(path):
            value = sent.pop(variable, None)
            if value is None or str(value) == "":
                # An empty segment would call another route, or none, rather than this operation.
                raise HeresayError(
                    "missing_path_parameter", f"{operation} needs {variable}, which its path names", reached=False
                )
            if str(value) in (".", ".."):
                # A URL's dot segments are removed, so the request would leave its route.
                raise HeresayError(
                    "invalid_path_parameter", f"{variable} cannot be {value!r}, a URL's dot segment", reached=False
                )
            path = path.replace(f"{{{variable}}}", quote(str(value), safe=""))
        headers = {}
        if expect_preview is not None:
            # The digest of the preview the caller showed, which a destructive act refuses to act past when it moved.
            headers[EXPECT_PREVIEW_HEADER] = expect_preview
        if route.by == "key":
            headers[IDEMPOTENCY_HEADER] = idempotency_key or self._idempotency_keys()
        elif idempotency_key is not None:
            # A key the operation does not take would be dropped, and a retry under it would guard nothing.
            raise HeresayError(
                "idempotency_key_not_taken", f"{operation} is not idempotent by key, so it takes none", reached=False
            )
        # A retry is safe for a read, and for a write whose repeat the service answers as the first (by its key, which
        # is the same on every attempt, or by its content); any other write is tried once.
        idempotent = route.effect == "read" or route.by in ("key", "content")
        if route.method == "GET":
            query = {name: value for name, value in sent.items() if value is not None}
            answer = await self._request(
                route.method, path, params=query, headers=headers, idempotent=idempotent, stating=stated
            )
        else:
            answer = await self._request(
                route.method, path, json=sent, headers=headers, idempotent=idempotent, stating=stated
            )
        return answer.body

    async def _route(self, operation: str) -> _Route:
        """Where ``operation`` is served and how it may be tried again, read from the catalogue once, and kept only
        once it is read whole.

        :raises HeresayError: ``unknown_operation``, with the service's problem object, when no operation has the name
            (the catalogue refuses it ``invalid_field`` at ``operations[0]``); ``operation_not_allowed`` when one has
            it and this key may not call it (the catalogue lists only what the key may call); each sent nothing of
            the operation, so ``reached`` is False. ``unexpected_response`` for a catalogue answer that does not match
            the contract
        """
        if operation not in self._catalogued:
            try:
                answer = await self._request(
                    "POST", "/operation/list", json={"operations": [operation], "detail": "full"}
                )
            except HeresayError as error:
                if error.code == "invalid_field" and error.errors[:1] == [("operations[0]", "invalid_field")]:
                    raise HeresayError(
                        "unknown_operation",
                        f"no operation is named {operation}",
                        status=error.status,
                        error_class=error.error_class,
                        request_id=error.request_id,
                        errors=error.errors,
                        reached=False,
                        problem=error.problem,
                    ) from error
                raise
            listed = _shaped("POST /operation/list", answer, _routes)
            if not listed:
                raise HeresayError(
                    "operation_not_allowed", f"{operation} is not an operation this key may call", reached=False
                )
            self._catalogued[operation] = listed[0]
        return self._catalogued[operation]

    # --- Transport -------------------------------------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        contract: bool = True,
        idempotent: bool = True,
        stating: str | None = None,
        until: float | None = None,
    ) -> _Answer:
        """One call, tried again on a retryable answer while the policy allows, when the call is idempotent. No
        answer at all is raised at once as ``unreachable``.

        A tell is idempotent through its key, and a read changes nothing, so every call the contract has today
        is; a call that is not must pass ``idempotent=False`` and is then tried once. An ``internal`` error is
        tried again once, as the contract allows for idempotent calls. ``stating`` is the contract version the call
        states in place of :data:`CONTRACT_VERSION`, checked against the handshake by :meth:`_stating`. ``until``, a
        time of the client's ``monotonic`` clock, bounds every attempt by what is left of it, and no retry is made whose
        wait would end past it.
        """
        if contract and self.handshake is None:
            raise RuntimeError("call connect() first: the handshake checks the service before any data call")
        base: dict[str, str] = {}
        if contract:
            base[CONTRACT_HEADER] = stating or CONTRACT_VERSION
        base.update(headers or {})
        url = f"{self._base_url}{path}"
        retried_internal = False
        attempt = 0
        # Whether any attempt so far may have reached the service, which a later attempt's failure does not undo.
        reached = False
        while True:
            # The bearer is asked for on every attempt: a bearer function's credential may be good for one request
            # alone (the admin's assertion of a person, which the service accepts once).
            sent = {"Authorization": f"Bearer {self._bearer()}", **base}
            timeout = self._timeout if until is None else max(0.0, min(self._timeout, until - self._monotonic()))
            try:
                response = await self._http.request(
                    method, url, json=json, params=params, headers=sent, timeout=timeout
                )
            except httpx.TransportError as error:
                # Not retried: a service that does not answer is failed at once, so the caller can carry on
                # without reuse (architecture.md, Service down) instead of waiting out every retry's timeout.
                raise HeresayError(
                    "unreachable",
                    f"no answer from Heresay ({type(error).__name__})",
                    reached=reached or not isinstance(error, _BEFORE_SENDING),
                    timed_out=isinstance(error, httpx.TimeoutException),
                ) from error
            reached = True
            if response.is_success:
                try:
                    answer: dict[str, Any] = response.json()
                except ValueError as error:
                    raise HeresayError(
                        "unexpected_response",
                        f"HTTP {response.status_code} with a body that is not JSON",
                        status=response.status_code,
                        request_id=response.headers.get("request-id"),
                    ) from error
                return _Answer(answer, response.status_code, response.headers.get("request-id"))
            failure = _problem(response)
            again = failure.retryable or (failure.code == "internal" and not retried_internal)
            if not (idempotent and again and attempt < len(self._retry.waits)):
                raise failure
            retried_internal = retried_internal or failure.code == "internal"
            wait = self._retry.waits[attempt] * (1 + self._retry.jitter * self._jitter_draw())
            wait = max(wait, _retry_after(response))
            if until is not None and self._monotonic() + wait >= until:
                # A retry that could not be answered in time is not made: the caller has its answer, a refusal, now.
                raise failure
            log.warning(
                "Heresay %s %s failed with %s (request %s); trying again in %.2f s",
                method,
                path,
                failure.code,
                failure.request_id,
                wait,
            )
            attempt += 1
            await self._sleep(wait)


@dataclass(frozen=True)
class _Route:
    """What ``call`` reads of an operation's catalogue entry: where it is served, its effect, and how it is
    idempotent (``key``, ``content``, or None)."""

    method: str
    path: str
    effect: str
    by: str | None


def _routes(body: dict[str, Any]) -> list[_Route]:
    """Each operation a catalogue answer lists, as the client calls it."""
    found = []
    for entry in _list(body, "operations"):
        http = _object(entry, "http")
        idempotency = _object(entry, "idempotency", nullable=True)
        by = None if idempotency is None else _str(idempotency, "by")
        found.append(_Route(_str(http, "method"), _str(http, "path"), _str(entry, "effect"), by))
    return found


def _part(body: dict[str, Any]) -> tuple[KeptDocument, dict[str, Any] | None]:
    """One part of a document's text, and the parameters its cut's ``continue`` reads on with, or None when the answer
    is complete. Every part says ``complete`` at the minor this client states; one that does not is misshapen."""
    part = KeptDocument(
        document=_str(body, "document"),
        length=_int(body, "length"),
        start=_int(body, "start"),
        end=_int(body, "end"),
        text=_str(body, "text"),
        mime_type=_str(body, "mime_type", nullable=True),
        stamp=Stamp.read(_object(body, "stamp")),
    )
    if _bool(body, "complete"):
        return part, None
    for cut in _list(body, "cuts"):
        onward = cut.get("continue") if isinstance(cut, dict) else None
        if isinstance(onward, dict) and onward.get("action") == "document.get":
            start = _int(_object(onward, "params"), "start")
            # The next part starts where this one ended, and this one moved: anything else would join an overlap or a
            # gap into a text that looks whole, or read on for ever.
            if not (start == part.end and part.start < part.end < part.length):
                raise Misshapen(f"a cut reads on from {start}, where its part is [{part.start}, {part.end})")
            return part, {"start": start}
    raise Misshapen("an incomplete document carries no cut that reads on")


def _read(
    body: dict[str, Any], limit: int | None, min_store_state: int | None, on_behind: str | None
) -> dict[str, Any]:
    for name, value in (("limit", limit), ("min_store_state", min_store_state), ("on_behind", on_behind)):
        if value is not None:
            body[name] = value
    return body
