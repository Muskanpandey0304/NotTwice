# 0014: An unread lookup reply is never taken for "not found"

- **Status:** accepted
- **Date:** 2026-12-15

## Context

The guard read lookup replies in one shape only, the lab's: a list called `items`, times as numbers. A reply under another name, or with text dates, held nothing it recognised, so it counted as "not found". Where the contract allowed a resend, the request was sent a second time although the first had worked.

## Decision

A contract can describe the reply: where the list is (`items_field`), what an item calls each argument (`item_fields`) and when it was made (`time_field`). Times may be seconds or milliseconds since 1970, or ISO 8601 text with a time zone.

"Not found" is concluded only from a reply that was understood. If there is no list, an item is not an object, a matching item's time cannot be read, or an item lacks a field needed to tell, a person decides. A field the lookup was asked for by (`lookup_args`) may be left out of the items. A time cut to whole seconds or milliseconds counts if the real moment could be after the send.

## Consequences

- A service with another reply format leads to a question for a person, with the reason in the journal, and not to a second send.
- The lookup must still return every matching item made since the request. The guard does not follow pages.
- Times without a zone are not guessed, so such a service always asks until it gives one.
