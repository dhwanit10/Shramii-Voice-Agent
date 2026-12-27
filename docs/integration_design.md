# Integration design: voice agent and booking platform

This is a design, not built code: the project today runs a simulated call with mock data.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 150, "rankSpacing": 110, "wrappingWidth": 340}}}%%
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

**Already in the project:** the LangGraph workflow, outbox, unique slot indexes, unique `(call_id, turn)`, saved graph state and the do-not-call flag. **To add:** the HTTP APIs, webhooks, telephony, call retries and calling hours.

## One call, end to end

1. The platform creates a booking and asks the agent to confirm it.
2. The agent checks the do-not-call flag, then asks the telephony provider to call.
3. The customer confirms, cancels or reschedules, then gives the repair details.
4. The agent checks availability and updates the booking. If the platform refuses the slot, the customer is not told it is booked.
5. The agent reports the outcome. Unclear or urgent cases go to the service team.

## APIs (to add)

| API | Served by | Purpose | Key fields |
|---|---|---|---|
| `POST /api/bookings/confirmations` | Agent | Ask for a confirmation call | `booking_id`, `customer_id`, `phone`, `service_date`, `slot` |
| `GET /api/technicians/availability` | Platform | Find free places | query `date`, `slot`; returns `technician_id` |
| `PATCH /api/bookings/{id}` | Platform | Confirm, cancel or move a visit | `status`, `slot`, `technician_id`, `call_id` |
| `POST /api/webhooks/call-status` | Agent | Receive call progress and key presses | `call_id`, `status`, `digits`, `event_id` |
| `POST /api/human-handoff` | Service team | Open a case for a person | `call_id`, `customer_id`, `priority`, `reason`, `transcript` |

## Webhooks (to add)

| Event | Direction | Effect |
|---|---|---|
| Booking created | Platform to agent | Schedule a confirmation call |
| Appointment updated | Platform to agent | Refresh or stop the pending call |
| Call completed | Agent to platform | Record the outcome |
| Customer opted out | Agent to platform | Block automated calls everywhere |
| Human handoff created | Agent to team | Alert staff, urgent cases first |

Each webhook is signed, and the receiver checks the signature. Each carries an `event_id`; a repeated event is ignored.

## Data ownership

The booking platform is the source of truth for customers, bookings and technicians. The agent keeps a working copy and owns the call data.

| Store | Names | Holds |
|---|---|---|
| PostgreSQL (`shramii`) | `customers`, `technicians`, `visits`, `technician_schedule` | Working copy of bookings |
| PostgreSQL (`shramii`) | `waiting_list`, `call_responses`, `mongo_outbox` | Agent's own records |
| PostgreSQL | LangGraph checkpoint tables | Saved state of each call |
| MongoDB | `call_transcripts`, `extracted_details`, `agent_decision_logs`, `human_handoff_cases` | One document per call |

## Failure handling

- **Retries:** exponential backoff, for temporary errors only (timeouts, 429, 5xx). *To add for platform and telephony calls; model calls already retry once.*
- **Idempotency keys:** every write sends one, such as `call_id` plus action. *To add;* replies are already unique per `(call_id, turn)`.
- **Duplicate bookings:** unique indexes allow one active visit per technician slot and one place per visit. *Exists.*
- **Workflow state:** saved per `call_id`, so a call resumes after a restart. *Exists.*
- **No answer:** recorded and the visit stays pending (*exists*). *To add:* a retry limit and allowed calling hours.
- **Human handoff:** unclear or urgent cases go to a person, with the transcript. *Exists;* team delivery is to add.
- **Opt-out:** `do_not_call` is checked before a call (*exists*) and synced with the platform (*to add*).
- **MongoDB unavailable:** documents wait in the outbox and are sent later. *Exists.*
