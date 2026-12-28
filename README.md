# Shramii Voice Agent

A small AI agent that "calls" a customer, confirms tomorrow's repair visit, collects details and decides what happens next. The calls are **simulated** in a web page. No real phone rings, and all people and prices are made up.

<video src="public/ShramiiVideo.mp4" controls width="100%">
  Your browser does not support embedded video. <a href="public/ShramiiVideo.mp4">Watch ShramiiVideo.mp4</a>.
</video>

## The problem

A home appliance repair service has 10 visits booked for tomorrow, 3 technicians and 4 customers on a waiting list. It wants to confirm each visit by phone, so technicians do not reach locked or unready homes.

## Features

- A menu call: press 1 to confirm, 2 to cancel, 3 to reschedule.
- Replies in English, Hindi or Hinglish, turned into structured JSON.
- A technician schedule with no double booking, and a waiting list that fills freed places.
- Urgent or unclear cases go to a queue for a person.
- Answers to questions from an FAQ, price list and policies (RAG).
- A web console with a dashboard, call simulator and case queue, plus optional voice.

## Architecture

```mermaid
flowchart TD
    UI["Streamlit console"] --> CA["calling_agent"]
    subgraph G["LangGraph workflow"]
        CA --> W["wait_for_customer (pause)"] & DA["detail_agent"] & DC["decision_agent"] & P["persistence"]
        W --> CA & DA
        DA --> W & DC & P & R["rag_tool"] & H["human_handoff"]
        R --> W & DC & H
        DC --> W & H & S["scheduling_tool"]
        S --> DC & P
        H --> P
    end
    DA & R -.-> LLM["Gemini"]
    R -.-> C[("Chroma")]
    S & P --> PG[("PostgreSQL")]
    PG -- outbox --> MG[("MongoDB")]
```

Every agent and tool can also go to `human_handoff` if it hits an error. [docs/flow_diagram.md](docs/flow_diagram.md) shows every route and explains each step. It is made from the real graph with `python -m scripts.export_diagram`, so run that again after changing the workflow.

**The main idea:** the LLM only interprets language. Python rules decide. PostgreSQL enforces.

| Technology | Why it is used |
|---|---|
| LangGraph | A call has steps, branches and pauses. A graph shows them clearly and can save and resume them. |
| LangChain | Prompts, model calls, structured output, text splitting and the Chroma link. Structured output means the model fills a fixed form instead of writing free text. |
| Gemini | Reads Hindi, Hinglish and English, writes RAG answers and transcribes recordings. |
| Chroma | A small local search index for the knowledge base. No extra server. |
| PostgreSQL | Bookings need strict rules and transactions. |
| MongoDB | Call records are nested documents whose shape varies. |
| LangSmith | Shows each step of a run, so you can see why something happened. |
| Streamlit | A web UI in Python, so the project stays in one language. |

## Quick start (Docker)

```powershell
Copy-Item .env.example .env     # only if you have no .env yet; then add GOOGLE_API_KEY
docker compose up --build
```

Open <http://localhost:8501>. Details are under Setup B.

## Setup A: local PostgreSQL and MongoDB Atlas

You need: [uv](https://docs.astral.sh/uv/), PostgreSQL 14 or newer running on your computer, a MongoDB Atlas cluster, and a [Gemini API key](https://aistudio.google.com/apikey).

Run these in PowerShell, in the project folder:

```powershell
uv venv --python 3.12
.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env                      # fill in the values
python -m scripts.init_db         # creates the database, tables and demo data
python -m scripts.build_index     # builds the search index (needs GOOGLE_API_KEY)
python -m streamlit run ui/main.py
```

On macOS or Linux, use `source .venv/bin/activate` instead of the activate script, `cp .env.example .env`, and any text editor.

In `.env`, set at least `POSTGRES_PASSWORD`, `MONGODB_URI` and `GOOGLE_API_KEY`. In Atlas, add your IP address under **Network Access**. If you skip `build_index`, the index is built when the first question is asked.

## Setup B: Docker Compose

The quick start command starts three containers. The app creates its tables and demo data by itself.

| Service | Address on your computer |
|---|---|
| App | <http://localhost:8501> |
| PostgreSQL 17 | `localhost:5433` |
| MongoDB 8 | `localhost:27018` |

Docker uses **its own databases**, not the ones in `.env`. The compose file overrides the database settings. It reads `.env` only for the other values, such as the Gemini and LangSmith keys. Without a key the app still starts, but typed replies go to a person.

Stop with `docker compose down`. Add `-v` to also delete the Docker data.

## Environment variables

| Name | Default | What it is |
|---|---|---|
| `POSTGRES_HOST`, `POSTGRES_PORT` | `localhost`, `5432` | PostgreSQL server |
| `POSTGRES_USER` | `postgres` | User name |
| `POSTGRES_PASSWORD` | empty | Required |
| `POSTGRES_DB`, `POSTGRES_TEST_DB` | `shramii`, `shramii_test` | Keep these names |
| `POSTGRES_SSLMODE` | `disable` | Use `require` for hosted PostgreSQL |
| `MONGODB_URI` | empty | Required, for example `mongodb+srv://USER:PASSWORD@CLUSTER.mongodb.net/` |
| `MONGODB_DB`, `MONGODB_TEST_DB` | `shramii`, `shramii_test` | Keep these names |
| `GOOGLE_API_KEY` | empty | Needed for AI extraction, RAG and voice |
| `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` | `gemini-3.5-flash-lite`, `gemini-embedding-2` | Text and search models |
| `BATCH_PAUSE_SECONDS` | `2` | Wait after each batch call that uses Gemini |
| `LANGSMITH_TRACING` | `false` | Set `true` to record traces |
| `LANGSMITH_API_KEY` | empty | Your LangSmith key |
| `LANGSMITH_PROJECT` | `shramii-voice-agent` | Project name, for a workspace that lists projects |
| `LANGSMITH_AGENT_ID`, `LANGSMITH_AGENT_ENVIRONMENT` | empty | For a workspace that lists agents. Set both or neither. They replace `LANGSMITH_PROJECT` |
| `LANGSMITH_WORKSPACE_ID` | empty | Only if your key can use several workspaces |
| `LANGSMITH_ENDPOINT` | `https://api.smith.langchain.com` | API address of your region, for example `https://aws.api.smith.langchain.com` |

## Common problems

| Problem | What to do |
|---|---|
| MongoDB is not connected | Add your current IP address to the Atlas access list. |
| MongoDB rejects the login | Percent-encode special characters in the password inside `MONGODB_URI` (`@` becomes `%40`). |
| Port already in use | Run `python -m streamlit run ui/main.py --server.port 8502`, or stop the other program. |
| "These visits are for ..., not tomorrow" | The demo data is old. Click **Reset demo data** in the sidebar, or run `python -m scripts.init_db --reset`. Both delete all calls and cases. |
| "Gemini's request limit was reached" | Wait a minute. For batch calls, raise `BATCH_PAUSE_SECONDS`. A daily limit needs a wait until the next day. |
| The first page load is slow | The AI packages are large and load once. Open each page once before a demo. |

## How the LangGraph workflow works

| Node | Job |
|---|---|
| `calling_agent` | **Calling agent.** Greets, reads the menu, handles keys and no answer. No LLM. |
| `wait_for_customer` | Pauses until the next key or reply. |
| `detail_agent` | **Detail agent.** Checks danger and opt-out, then reads the reply with Gemini and collects the problem, landmark and time. |
| `decision_agent` | **Decision agent.** Picks the action and writes a one-line reason. |
| `rag_tool` | Answers a question from the knowledge base. |
| `scheduling_tool` | Changes the booking in PostgreSQL. |
| `human_handoff` | Creates a case for a person. |
| `persistence` | Saves the finished call and sends documents to MongoDB. |

**The Decision agent uses fixed rules and no LLM.** Booking decisions must be predictable, testable and explainable. A model could give different answers for the same call.

**Shared state.** All nodes read one `CallState` (`app/graph/state.py`): who is called, the conversation, extracted details, the customer's choice, the booking, the decision and the handoff request. A node returns only what it changed. The conversation and step logs are appended.

**Conditional routes.** A node writes the next node's name in `next_node`. LangGraph follows it only along routes listed in `app/graph/routing.py`. After a pause, a reply to the menu goes to the Calling agent. Later replies go to the Detail agent.

**Pause and resume.** `wait_for_customer` calls `interrupt()`. LangGraph saves the state in PostgreSQL, using the call ID as the thread ID. The next input resumes with `Command(resume=...)`. A page refresh does not lose a call. The node only waits, because LangGraph runs it again from the start on resume.

Limits in `app/graph/rules.py`: the third wrong key ends the call, the agent asks for details at most twice, confidence below 0.6 goes to a person, and after 8 replies the agent stops asking and hands over.

## Scheduling and double booking

There are four slots: 09:00-11:00, 11:00-13:00, 14:00-16:00 and 16:00-18:00. With 3 technicians that is 12 places. The demo starts with 10 booked and 2 free.

- "Morning" means the first two slots, "afternoon" the last two, "evening" the last one.
- "After lunch" is unclear and is never booked.
- A full slot: the agent offers up to two free slots, keeping the current one, or the waiting list.
- A failed move keeps the old place.
- A cancelled visit frees its place. It goes to the longest-waiting customer who wants that slot. That visit is "not confirmed yet", because nobody has called them.
- A visit under review changes only when a person resolves it.

**No double booking.** The database itself refuses it, with two unique indexes on active rows of `technician_schedule`:

- `one_active_visit_per_technician_slot` on `(technician_id, service_date, slot)`
- `one_active_place_per_visit` on `(visit_id)`

Every change runs in a **transaction** (all or nothing). It first takes a PostgreSQL advisory lock for that date, so changes happen one at a time. Booking uses `INSERT ... ON CONFLICT DO NOTHING`.

## Human handoff

A call goes to a person for: danger (burning, smoke, sparks, shock, fire, gas), an unclear time or reply, low confidence, an unsupported request, missing details, an unknown answer or price, a booking that could not be changed, or a technical error.

Danger words are checked by plain Python **before** the LLM, so this works even when Gemini is down. The customer gets a short safety message, and the case is marked urgent.

Cases appear under **Cases for a person**, urgent first. Each shows the customer, appliance, problem, priority, reason, transcript, next action, time and status (waiting, assigned or resolved). Resolving lets a person keep the time, move it or cancel the visit. The agent never claims a person has already looked at a case.

## Databases

| Data | Where | Why |
|---|---|---|
| Customers, technicians, visits, schedule, waiting list, call responses | PostgreSQL | Linked records that need foreign keys, unique rules and transactions |
| Saved state of each call | PostgreSQL | LangGraph's checkpointer |
| Call transcripts, extracted JSON, decision logs, handoff cases | MongoDB | Nested documents, read as a whole, one per call |

**Schema** (`app/db/schema.sql`, PostgreSQL schema `shramii`): `customers`, `technicians`, `visits`, `waiting_list`, `technician_schedule`, `call_responses`, `mongo_outbox`. LangGraph adds its checkpoint tables.

**MongoDB collections:** `call_transcripts`, `extracted_details`, `agent_decision_logs`, `human_handoff_cases`.

**The outbox.** One transaction cannot cover two databases. So each document is first saved in the `mongo_outbox` table, together with the booking change. Then it is sent to MongoDB. If MongoDB is down, the document stays in PostgreSQL. It is sent after a later call, after a case is changed, or with **Send now** on the cases page.

### SQL: tomorrow's schedule by technician

From `sql/tomorrow_schedule.sql`:

```sql
-- Tomorrow's schedule by technician. "Tomorrow" means tomorrow in India.
SELECT
    t.technician_id,
    t.full_name AS technician,
    s.slot,
    s.service_date,
    v.visit_id,
    c.customer_id,
    c.full_name AS customer,
    v.appliance,
    v.problem,
    v.landmark,
    v.status,
    v.needs_human
FROM shramii.technician_schedule AS s
JOIN shramii.technicians AS t ON t.technician_id = s.technician_id
JOIN shramii.visits AS v ON v.visit_id = s.visit_id
JOIN shramii.customers AS c ON c.customer_id = v.customer_id
WHERE s.status = 'active'
  AND s.service_date = (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.technician_id, s.slot;
```

### MongoDB: all cases sent to a human

From `sql/human_cases.md`. Run it in `mongosh` or Compass, in the `shramii` database:

```javascript
db.human_handoff_cases.find({}).sort({ priority: -1, created_at: 1 })
```

### One saved document

**Shortened example data**, showing the shape of an `agent_decision_logs` document. It is not copied from a real run.

```json
{
  "call_id": "call-0123456789ab",
  "customer_id": "C104",
  "visit_id": 4,
  "decision": "human_handoff",
  "priority": "urgent",
  "reason": "Customer reported a possible danger: \"A burning smell is coming from my washing machine.\"",
  "call_status": "completed",
  "transcript": [
    { "speaker": "customer", "text": "A burning smell is coming from my washing machine.", "input_type": "speech" }
  ],
  "extracted_details": { "appliance": null, "problem": null, "language": "English", "is_urgent": true, "needs_human": true },
  "handoff": { "priority": "urgent", "next_action": "Call the customer now about their safety. Decide about the visit after that." },
  "execution_logs": [ { "node": "detail_agent", "status": "done" } ]
}
```

## RAG (answering questions)

RAG means: find the right text first, then let the model answer from that text only.

1. Load the three Markdown files in `data/knowledge/` (FAQ, price list, policies).
2. Split them by heading, and long sections into pieces of 600 characters.
3. Turn each piece into an **embedding** (768 numbers that capture meaning).
4. Store them in Chroma, using cosine distance.
5. For a question, take the 4 closest pieces.
6. Drop pieces with a distance above **0.35**. Lower means more related.
7. Gemini writes a short answer from what is left.
8. Python checks it. A price question needs a matching price-list item, and only that item's amounts are allowed.

If any step fails, the customer hears that the information is not available, and in a call a case is created. Compressor replacement is deliberately missing from the price list. **All prices are mock demo prices.** How the limit was chosen: [outputs/rag_tuning.md](outputs/rag_tuning.md).

The **Ask a question** page shows the answer and sources. It does not create a case.

## LangSmith (tracing)

The app works without it. To turn it on:

1. Create a key at <https://smith.langchain.com>.
2. In `.env`, set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY=...`.
3. If your workspace lists **agents**, also set the agent's ID and environment:

   ```text
   LANGSMITH_AGENT_ID=voice-agent
   LANGSMITH_AGENT_ENVIRONMENT=local
   ```

   They replace `LANGSMITH_PROJECT`, which is then ignored. The environment is `local`, `development`, `staging` or `production`. If your workspace lists **projects**, leave both empty.
4. If your account is not in the default US region, set `LANGSMITH_ENDPOINT`, for example `https://aws.api.smith.langchain.com`.
5. Restart the app. The sidebar shows **Tracing: On**, and **Call a customer** shows where the traces go.

Every step of a call carries the call ID as `thread_id`, so LangSmith shows a call as one thread. The other labels are the call ID, customer ID and model name, never a phone number or address.

Traces include the graph steps, model calls, knowledge search and errors. They also contain the customer's words, so use mock data only.

**Record the two traces.** This needs the Gemini key and tracing turned on:

```powershell
python -m scripts.record_traces
```

It resets the `shramii_test` databases, makes two real scripted calls and writes their **private** links to `outputs/langsmith_traces.md`. Each call is one trace. The names end in a random ID:

- `Successful call C101 ...`: confirms, details extracted, technician assigned.
- `Failed call C108 ...`: asks an unknown price, handed to a person.

Calls made on **Call a customer** show as several traces instead, one for each input, in one thread.

**Share them.** Look at both traces first, then run:

```powershell
python -m scripts.record_traces --share
```

It makes those same two traces public and adds the public links to the file. It makes no new calls. Anyone with a link can read the whole trace. To undo this, open the trace in LangSmith, choose **Share** and turn the link off. Recording again does not make old traces private.

Trace links: See [outputs/langsmith_traces.md](outputs/langsmith_traces.md).

## Tests

```powershell
python -m pytest                    # all offline tests (no Gemini calls)
python -m pytest -m live            # tests that call real Gemini (uses your quota)
python -m scripts.run_test_cases    # the 8 assignment cases, written to a report
ruff check .
mypy
```

Tests use only the `shramii_test` databases. Tests that need a database are skipped if it cannot be reached.

### The 8 cases: expected behaviour

| # | Customer | What the system does |
|---|---|---|
| 1 | Presses 7 | Saves it, repeats the menu. Booking unchanged. |
| 2 | No answer | Saves it. Visit stays not confirmed. |
| 3 | Presses 1, then "I will not be home" | Withdraws the confirmation, asks cancel or move. |
| 4 | "After lunch, maybe" | Sends to a person. Place kept. |
| 5 | Wants a full slot | Offers free slots or the waiting list. |
| 6 | Burning smell | Safety message, urgent case, no routine booking. |
| 7 | Unknown cost | Gives no price, sends to a person. |
| 8 | "Do not call me again" | Saves the flag. Later calls are blocked. |

Actual results: See [outputs/test_report.md](outputs/test_report.md).

## JSONL examples

[outputs/training_examples.jsonl](outputs/training_examples.jsonl) holds 10 examples that turn Hindi or English replies into the JSON format. They are **illustrative only**. No model was trained or fine-tuned with them.

## Integration design

[docs/integration_design.md](docs/integration_design.md) shows how this would plug into a booking platform (design only, not built).

## Deliverables

| Artifact | Location |
|---|---|
| Code repository & setup steps | [README.md](README.md) |
| LangSmith traces (1 success, 1 failed) | [outputs/langsmith_traces.md](outputs/langsmith_traces.md) |
| LangGraph flow diagram | [docs/flow_diagram.md](docs/flow_diagram.md) |
| 1-page integration design | [docs/integration_design.md](docs/integration_design.md) |
| 8 test case results | [outputs/test_report.md](outputs/test_report.md) |
| 10 JSONL training examples | [outputs/training_examples.jsonl](outputs/training_examples.jsonl) |
| SQL & MongoDB queries | [sql/tomorrow_schedule.sql](sql/tomorrow_schedule.sql) and [sql/human_cases.md](sql/human_cases.md) |

## Limitations

- Calls are simulated. There is no telephony.
- The console has no login. Do not expose it to the internet.
- Every technician can repair every appliance, and there is only one service date: tomorrow.
- The danger check may raise false alarms. For example, "there is no smoke" still counts.
- The free Gemini tier has request limits. A failed AI step sends the call to a person.
- Unanswered calls are not retried, and a waiting customer who gets a place is not called automatically.
- No background job resends documents to MongoDB.
- Some fixed messages, such as "your visit is already cancelled", are English only.

## Future improvements

- Real telephony (for example Twilio or Exotel). The graph only receives `{type, value}` inputs, so a phone adapter can be added in front of it.
- Staff login and roles, technician skills and several days.
- Call retries, calling hours, staff alerts and a background worker for the outbox.

## Project structure

```text
app/      config, data types, db/, graph/, services/, rag/, simulation/
ui/       Streamlit console (main.py, views/)
data/     knowledge files and batch_script.json
sql/      the two required queries
scripts/  setup and utility commands
tests/    automated tests
docs/     flow diagram and integration design
outputs/  results and examples
```
