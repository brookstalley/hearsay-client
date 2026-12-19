# heresay-client changelog

What each release changes for a caller. A release states one contract version (`CONTRACT_VERSION`); the service
answers a client stating an earlier minor exactly as that minor promised, so a client is moved to a new release by
choice, never by the service.

## 0.11.0: contract 1.9, with calls stating 1.48, and any minor through `call`

Still contract 1.9 on every call but those that name their minor; nothing a caller sent before is sent otherwise.

| Change | What a caller sees |
|---|---|
| A call by name stating a newer minor | `call(operation, params, stating="1.14")` states that minor in place of the client's own, so the operation answers the fields it added: `term.list` and `term.get` at 1.14 answer a scheme's `sources`, `rank` and `hub` and, from 1.11, a relation's `flags`, which at 1.9 they leave out. Checked against the handshake before anything is sent: a minor the service serves nothing as new as is refused, `ContractMismatchError` with `contract_unsupported` and `reached` false, and one not written `MAJOR.MINOR` is `HeresayError` with `invalid_contract_version`, unsent. A call without it states 1.9, as before |
| A formal reading | `tell_formal(facts, reader=, source_event=, document=, audience="world", resolvers=(), replaces=None)` (`POST /tell/formal`) tells one reader version's formal reading of one kept document, its facts as `docs/formal/FORMAT.md` gives them, each signed by the reader's version (its signature), and answers a `FormalTold`: its `passages` (`PassageTold`: `key`, `statement`, `new`), each fact's formal version by its index and id (`FactTold`, `statement` None where its passage was refused), the `names` written, the formal versions a replaced reader's reading lost (`withdrawn`), and every loss (`LossTold`: `fact`, `path`, `what`, `effect` and `why`, such as `not_a_span`, `off_scale`, `speakers_apart` or `out_of_shape`, each read as text, so a kind of loss the service adds reaches the caller as it is). The facts, passages and formal versions are kept all or none; a retry with the same key stores nothing again, and the same reading told again under a new key stores nothing and answers the statements its first tell wrote. Three refusals are a caller's to tell apart by `code`: `reading_told` (the reader version told another reading of the document: tell it as a new reader version), `reading_withdrawn` (it told this one, and some of its facts were withdrawn since: a retry brings nothing back) and `reading_unheld` (the service could hold no fact of the reading and kept nothing: `HeresayError.problem["context"]["losses"]` lists every loss in `LossTold`'s shape, to correct before telling the reading again as the same reader version). States contract 1.48 (`FORMAL_CONTRACT`) and is refused before any request, `ContractMismatchError` with `contract_unsupported` and `reached` false, when the service serves no 1.48 |
| An ask | `ask(claim, facts, deadline_ms=None, run=None)` (`POST /ask/claim`, experimental) asks whether the pages Heresay keeps support each fact (`{"words", "names"}`) and answers the service's JSON as sent: each fact's supporting and contradicting pages, sources and speakers with their evidence, the pages looked at, the policy, and whether a bound or the deadline cut it. Every attempt shares one key, so a retry is answered as the first was and asks no judge again; a retry is made only while the deadline and `ASK_GRACE_S` (2 s) after it leave time to answer it, and each attempt is bounded by what is left. Refusals a caller tells apart by `code`: `asks_turned_off`, `ask_policy_missing`, `ask_budget_spent` (with `context.returns_on`) and `idempotency_in_flight`; a first pass that reached no judge is an answer, its pairs not judged `judge_unavailable`. A key that replays with no answer kept under it (its first request failed after the ask was recorded, or answered past its pending time) raises `AnswerNotKeptError` (`code` `answer_not_kept`, not retryable under that key, `stamp` the replay's): never returned as an answer; ask again with a new key. States 1.48 (`ASK_CONTRACT`) and is refused before any request, `ContractMismatchError` with `contract_unsupported` and `reached` false, when the service serves no 1.48. `HeresayClient` takes `monotonic`, the clock that deadline is read on |
| A record's quote as a line | `record_line(quote)` writes a record's quote, as an ask's answer sends it (its `kind`, `title`, `by`, `link` and `fields`, each with its `label`, its own `name` and its `value`), as one line of text: `<by> <kind> "<title>" (<link>): <label>: <value>; ...`, each field by its own name where it has no label. It reads what it is given and calls nothing; a part the quote lacks is left out |
| A page's date as written | `Fetch` takes `published`, a `Published(time, precision)`: when the page says it was published as written (`2026-12-09`, `day`), a calendar date and never an instant, beside `published_at`; a `published_at` that cannot fall in that time, in any zone, is refused `invalid_field` at `published`. A fetch given one states 1.48 and is refused before any request when the service serves no 1.48; one without is sent as before. `lookup_url` still states 1.9, whose witnesses carry no `published`: a caller that reads it back states 1.48 through `call` |

## 0.10.0: contract 1.9, with calls stating 1.34 and 1.42

Still contract 1.9 on every call but those below that name their minor, 1.34 or 1.42, which each states for itself;
nothing a caller sent before is sent otherwise.

| Change | What a caller sees |
|---|---|
| A run on the three tells, and who said it | `Fetch`, `Search` and `Utterance` take `run`, the product's own id for one task (1 to 128 letters, digits, `.`, `_`, `~` or `-`): a tell given one states contract 1.42 (`CLAIMS_CONTRACT`) and is kept under the run, and one without is sent as before. `lookup_said(proposition=, source_event=, ...)` (`POST /lookup/said`) answers a `SaidPage`: up to 200 statements of a proposition or read from a told event (or both: the proposition's statements read from that event), each a `ClaimedStatement` (its `evidence` as `lookup` shows it, `claimant_kind`, `proposition`, `relayed_by`), the page's claimant `groups` counted to 1,000, and `next_cursor`; `claimant_kind`, `claimant`, `reader` and `run` narrow it, and a run the product never told answers nothing. Each states 1.42 and is refused before any request, `ContractMismatchError` with `contract_unsupported` and `reached` false, when the service serves no 1.42 |
| Whether what a product told has been read | `reading_reached(store_state, run=None)` (`POST /reading/reached`) answers a `ReadingReached`: whether every unit the product told at or below `store_state` (the stamp's, from its last tell) has reached an end (`reached`), the watermark it may pin past its own deadline (`reached_through`, None before the follower first walked the product), the follower's last pass that walked it, which may have left it where it was (`checked_at`), and its last beat (`follower_beat_at`, so a stalled follower is seen), what is pending past it (`pending`: `count`, `more`, `through`, or `why` of `rules_differ`), how the counted units ended (`ends`: `read`, `refused`, `failed`, `not_read`) and a cap that holds a pending route (`held`: `by`, `until`). `run` narrows the count past the watermark to that run's units, and one the product never told by `store_state` is refused, `HeresayError` with `not_found`. States 1.42 and is refused before any request, `ContractMismatchError` with `contract_unsupported` and `reached` false, when the service serves no 1.42 |
| A document told in parts | `tell_part(segments)` tells one part (`POST /tell/part`), each segment a `TextSegment` or a `ChildSegment` naming a part already told, and answers a `PartTold` (`address`, `chars`, `new`); `part_held(addresses)` (`POST /part/held`, at most 100) answers a `PartsHeld` of those of the caller's own parts the service holds; `tell_fetch(..., root=True)` tells a fetch whose `document` names its root by `sha256` alone. Each states contract 1.34 (`PARTS_CONTRACT`) and is refused before any request, `ContractMismatchError` with `contract_unsupported` and `reached` false, when the service's handshake serves no 1.34; the rest of the client works with such a service as before |
| A refusal carries its `Retry-After` | `HeresayError.retry_after`: the seconds the answer's `Retry-After` header asked the caller to wait, or None when it named none. The client's own retries wait at least that long, as before; a caller that makes none (`RetryPolicy(waits=())`) reads it here to wait itself, as the follower's catalogue load does when the service refuses it a tell |

## 0.9.0: contract 1.9

The client states contract 1.9. 1.8 added the operations `token.list`, `token.mint`, `token.revoke`, `act.list` and
`act.get`; 1.9 adds `term.list`, `term.get`, `curation.check`, `curation.inbox`, `product.list`, `key.list`,
`store.figures`, `schema.get`, `usage.figures`, `usage.failures`, `activity.figures`, `run.get`, `run.list` and
`intake.figures`, and `from: "release"` on `curation.load`. The client has no typed method for any of them: `call` reaches each by name. What a caller sees
change:

| Change | What a caller sees |
|---|---|
| The bearer can be a function | `HeresayClient`'s `key` may be a function called for each request, and again for each retry of one, which gives the bearer to send: the admin presents a fresh 60-second assertion of the signed-in person on every attempt this way, since the service accepts each once. A string is sent as before |
| A destructive act can be held to its preview | `call(..., expect_preview=digest)` sends the digest of the preview the caller showed as `Heresay-Expect-Preview`, which a destructive act refuses to act past when what it previewed has moved. Not sending it changes nothing |
| `curation.load` takes `from: "release"` | `call("curation.load", **{"from": "release"})` loads the curation directory the running service ships. A request stating 1.8 or earlier is refused `from` as `unknown_field`. `load_curation` sends the body as before |

The typed methods are unchanged, and nothing a 0.8.0 caller sent is sent otherwise but the contract header, which
states 1.9.

**Adopt 0.9.0 only once the service you call serves 1.9, and it is published only then.** The client refuses at
start-up a service whose newest minor is older than its own (`ContractMismatchError`, code `contract_unsupported`,
with `client_contract` 1.9 and `served_newest` the service's): v0.16.0, which serves 1.8, is refused, and a consumer
refused there makes no call. If the service is rolled back to one serving only 1.8, move back to 0.8.0 first, which
states 1.7 and is served by 1.8 and 1.9 alike.

## 0.8.0: contract 1.7

The client states contract 1.7. What a caller sees change:

| Change | What a caller sees |
|---|---|
| A token's display name on a curation load | `CurationToken.display_name`, `(name, lang)` or None: the source's own word for the token, shown in its place and never matched. A load is whole for names: a token sent with none has none, and a name in force for it is withdrawn. `CurationLoaded` lists `named`, `renamed` and `unnamed` tokens, and a `CurationChange` carries the `display_name` the load gave its token |
| The kinds' structure on a curation load | `load_curation(..., structure=[CurationEntry(...)])`: each entry a kind within another (`kind`, `within`) or two kinds disjoint (`disjoint`), exactly one form. A load is whole for the structure: an entry in force that it does not send is withdrawn, so a load sent with none withdraws every entry. `CurationLoaded` reads `structure_declared`, `structure_withdrawn` and `structure_unchanged` |
| A mention's kind on a tell | `Mention.kind`, the curated kind the reader says the mention's entity is: the service states it as a kind claim made by the document. A kind not in force, or a store with no `has_kind`, is refused `not_found` at the mention's `kind`. A mention without `kind` is sent as before |
| The jitter and the fresh key can be given | `HeresayClient` takes `jitter_draw` (a number in [0, 1) for each retry, scaled by `RetryPolicy.jitter`) and `idempotency_keys` (makes the key a write by key is sent when none is given). Left out, they are `random.random` and `fresh_idempotency_key` (a random UUID), so a caller that gives neither sees no change |

The other typed methods are unchanged, and nothing a 0.7.0 caller sent is sent otherwise but `load_curation`'s body,
which now carries `display_name` on each token and `structure`.

**Adopt 0.8.0 only once the service you call serves 1.7.** The client refuses at start-up a service whose newest
minor is older than its own (`ContractMismatchError`, code `contract_unsupported`). If the service is rolled back to
one serving only 1.6, move back to 0.7.0 first. A curation load from 0.8.0 is whole for names and structure: loading
files that hold none withdraws the names and entries in force. A load from 0.7.0 leaves the names in force as they
are, but those of a token scheme it withdraws, which go with the scheme.

## 0.7.0: contract 1.6

The client states contract 1.6, which the service serves from v0.13.0. What a caller sees change:

| Change | What a caller sees |
|---|---|
| The stamp names the viewer and the environment | `Stamp.viewer` (the viewer the call read as: on a tell, the caller's product) and `Stamp.environment` (the service's). A 1.6 service sends both; a stamp without either is `unexpected_response` |
| A document is read in parts | `document()` with no `end` returns the whole text as before: from 1.6 the service answers one part of at most 20,000 UTF-8 bytes with a cut that reads on, and the client reads each part in turn, each from where the last ended; an answer whose parts do not join, or a part that does not say whether it is `complete`, is `unexpected_response`, never a text with a span missing or repeated. A call with `end` is one call, as before |
| A refusal teaches | A refusal to a request stating 1.6 carries the valid values at each failing path, a correct call of the operation, and for some codes a typed `context`. `HeresayError.problem` is the problem object as the service sent it, so a caller can read them; `code` is still the contract |
| The look-up's `as_of` is `valid_at` | A request stating 1.6 names the time a claim holds at `valid_at`, null only, and is refused `as_of`. The client's `lookup()` sends neither |
| Names take a grammar | A relation's name is `[a-z][a-z0-9_]*` and an identifier scheme `[a-z][a-z0-9_-]*`, optionally after a namespace and a colon; a request stating 1.6 that sends one outside it is refused `invalid_field` at its path. Every name Discodon sends today is in its grammar |
| Any operation by name | `call(operation, **params)` calls any operation the service serves to the key, reading where it is served from the catalogue (`operation.list`), with a fresh `Idempotency-Key` for a write under one unless `idempotency_key` is given, and returns the body as sent, a proposal's 202 included. Parameters are keywords, a mapping, or both, so any name can be one. A call is tried again only when it is a read or a write idempotent by key or by content. A name no operation has is `unknown_operation`, with the service's problem object and its nearest names; an operation the key may not call is `operation_not_allowed`. A path parameter that is missing or empty (`missing_path_parameter`), or `.` or `..` (`invalid_path_parameter`), and an `idempotency_key` given to an operation not idempotent by key (`idempotency_key_not_taken`), are refused before anything is sent, as are the two names above: each says `reached` False. A catalogue answer that does not match the contract is `unexpected_response`. A null is left out of a query |

The typed methods are otherwise unchanged.

**Adopt 0.7.0 only once the service you call serves 1.6.** The client refuses at start-up a service whose newest
minor is older than its own (`ContractMismatchError`, code `contract_unsupported`), and a consumer refused there makes
no call: production serves 1.6 from v0.13.0. The error carries `client_contract` (1.6), `served_newest` (the service's
newest minor of this major, or None) and `served` (every version its handshake lists). If the service is rolled back
to one serving only 1.5, move back to 0.6.0 first.

## 0.6.0

The client of the renamed service (`heresay-client`), stating contract 1.5.
