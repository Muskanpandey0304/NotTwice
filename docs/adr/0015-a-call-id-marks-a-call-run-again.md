# 0015: A call ID from the caller marks one call that is run again

- **Status:** accepted
- **Date:** 2026-12-15

## Context

LangGraph, a widely used agent framework, runs a node again when a run resumes after an interrupt, when the node is retried, and when a stopped run is resumed from its checkpoint. A tool that had already run in that node runs again. The occurrence rule saw a second call in the same session after the first was shown as done, took it for a deliberate repeat and sent it: a refund was made twice. The framework knows the two are one call; the guard did not.

## Decision

A caller can give each tool call an ID (`call_id`). A call whose ID was seen before, for the same action, is answered from what that call did, whatever the occurrence rule says. The journal records the ID together with the action, before anything is sent. The LangGraph node builds the ID from the thread ID (in a graph without one, LangGraph's name for the task, which a retry keeps), the ID of the model's message and the ID of the tool call. The message ID alone is not enough: LangChain's response cache hands out a reply again with the same one.

An ID is not believed if it now names another action, and an action that definitely failed may be sent again.

## Consequences

- A re-run after an interrupt, a retry, a crash, a restart or from an earlier checkpoint sends nothing twice, also without a named task.
- A caller that gives one ID to two identical requests loses the second, in the same run or a later one. The LangGraph node does so only when one thread gets the same cached reply twice.
- A checkpoint from before the model's reply asks the model again, which is a new request.
- The MCP protocol gives the proxy no such ID, so the proxy does not have this.
