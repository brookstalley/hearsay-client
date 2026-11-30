# heresay-client changelog

What each release changes for a caller. A release states one contract version (`CONTRACT_VERSION`); the service
answers a client stating an earlier minor exactly as that minor promised, so a client is moved to a new release by
choice, never by the service.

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
