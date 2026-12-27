# Integration design: voice agent and booking platform

This is a design. The project today runs simulated calls on mock data, with the workflow, both databases, the outbox and saved call state already built. The APIs, webhooks and telephony are still to add.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 150, "rankSpacing": 90, "wrappingWidth": 340}}}%%
flowchart TD
    BP["Booking platform"]
    AG["Agent service (LangGraph)"]
    TEL["Telephony provider"]
    PG[("PostgreSQL")]
    MG[("MongoDB")]
    TEAM["Service team"]

    BP -->|"POST /api/bookings/confirmations<br/>booking created, appointment updated"| AG
    AG -->|"GET /api/technicians/availability<br/>PATCH /api/bookings/{id}<br/>call completed, customer opted out"| BP
    AG -->|"start call"| TEL
    TEL -->|"POST /api/webhooks/call-status"| AG
    AG -->|"bookings, replies,<br/>call state, outbox"| PG
    PG -->|"outbox: transcripts,<br/>details, logs, cases"| MG
    AG -->|"POST /api/human-handoff<br/>human handoff created"| TEAM
    TEAM -->|"PATCH /api/bookings/{id}"| BP
```

If the platform refuses a slot, the customer is never told it is booked.

## APIs

| API | Served by | Purpose | Key fields |
|---|---|---|---|
| `POST /api/bookings/confirmations` | Agent | Ask for a confirmation call | `booking_id`, `phone`, `service_date`, `slot` |
| `GET /api/technicians/availability` | Platform | Find free places | `date`, `slot`; returns `technician_id` |
| `PATCH /api/bookings/{id}` | Platform | Confirm, cancel or move a visit | `status`, `slot`, `technician_id` |
| `POST /api/webhooks/call-status` | Agent | Receive call progress and keys | `call_id`, `status`, `digits` |
| `POST /api/human-handoff` | Service team | Open a case for a person | `call_id`, `priority`, `reason`, `transcript` |

## Webhooks

| Event | Direction | Effect |
|---|---|---|
| Booking created | Platform to agent | Schedule a confirmation call |
| Appointment updated | Platform to agent | Refresh or stop the pending call |
| Call completed | Agent to platform | Record the outcome |
| Customer opted out | Agent to platform | Block automated calls everywhere |
| Human handoff created | Agent to team | Alert staff, urgent cases first |

Webhooks are signed. Each carries an `event_id`, so a repeated event is ignored.

## Databases

- **Booking platform:** owns customers, bookings and technicians. The agent keeps a working copy.
- **PostgreSQL:** bookings, technician schedule, waiting list, customer replies, outbox and saved call state.
- **MongoDB:** transcripts, extracted details, decision logs and human handoff cases, one document per call.

## Failure handling

| Problem | Answer | Status |
|---|---|---|
| Temporary API error | Retry with exponential backoff, only for timeouts, 429 and 5xx | Model calls retry once; rest to add |
| Repeated request | An idempotency key (`call_id` plus action) on every write | Replies are unique; rest to add |
| Double booking | Unique indexes: one active visit per technician and slot | Exists |
| Restart during a call | The workflow state is saved per `call_id`, so the call resumes | Exists |
| No answer | Recorded, and the visit stays pending; then limited retries in calling hours | Retries to add |
| Unclear or urgent case | Human handoff with the transcript | Exists; team delivery to add |
| Opt-out | `do_not_call` is checked before every call and synced to the platform | Sync to add |
| MongoDB is down | Documents wait in the outbox and are sent later | Exists |
