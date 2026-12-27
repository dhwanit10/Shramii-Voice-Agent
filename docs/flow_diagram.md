# Call flow

This diagram is made from the real LangGraph graph. To update it, run `python -m scripts.export_diagram`.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__(["Call starts"]):::first
	calling_agent(calling_agent)
	detail_agent(detail_agent)
	decision_agent(decision_agent)
	rag_tool(rag_tool)
	scheduling_tool(scheduling_tool)
	human_handoff(human_handoff)
	persistence(persistence)
	wait_for_customer(wait_for_customer)
	__end__(["Call ends"]):::last
	__start__ --> calling_agent;
	calling_agent -.-> decision_agent;
	calling_agent -.-> detail_agent;
	calling_agent -.-> human_handoff;
	calling_agent -.-> persistence;
	calling_agent -.-> wait_for_customer;
	decision_agent -.-> human_handoff;
	decision_agent -.-> scheduling_tool;
	decision_agent -.-> wait_for_customer;
	detail_agent -.-> decision_agent;
	detail_agent -.-> human_handoff;
	detail_agent -.-> persistence;
	detail_agent -.-> rag_tool;
	detail_agent -.-> wait_for_customer;
	human_handoff --> persistence;
	rag_tool -.-> decision_agent;
	rag_tool -.-> human_handoff;
	rag_tool -.-> wait_for_customer;
	scheduling_tool -.-> decision_agent;
	scheduling_tool -.-> human_handoff;
	scheduling_tool -.-> persistence;
	wait_for_customer -.-> calling_agent;
	wait_for_customer -.-> detail_agent;
	persistence --> __end__;
	classDef default fill:#E2EFF9,stroke:#0B5C98,color:#12232F
	classDef first fill:#E6ECF1,stroke:#445865,color:#12232F
	classDef last fill:#E6ECF1,stroke:#445865,color:#12232F
```

If a step has several arrows, it follows one of them each time it runs.

## What each step does

| Step | What it does |
|---|---|
| `calling_agent` | Checks do-not-call, greets the customer, reads the menu and handles keys 1, 2 and 3. Repeats the menu after a wrong key. Uses no AI. |
| `wait_for_customer` | Pauses the call until the customer presses a key, speaks or hangs up. The paused call is saved in PostgreSQL. |
| `detail_agent` | Checks each reply for danger and do-not-call with keyword rules, then uses Gemini to understand it. Collects the problem, a landmark and a time, and asks for what is missing. |
| `decision_agent` | Decides with fixed Python rules whether to confirm, cancel, move or hand over the visit. Offers other times if a slot is full. Uses no AI. |
| `rag_tool` | Answers a question from the FAQ, price list and policies. If they have no confirmed answer, it does not guess and asks for a person. |
| `scheduling_tool` | Changes the booking in PostgreSQL, which prevents double booking. If the slot is full, it goes back to the Decision Agent. |
| `human_handoff` | Creates a case for a person with the priority, transcript and next action. The booked place is kept. |
| `persistence` | Saves the result in PostgreSQL and sends the documents to MongoDB. Every call ends here. |

## When a call goes to a person

- The customer reports danger, such as a burning smell, smoke, sparks or a shock. This case is urgent.
- The time or the reply is unclear, such as "after lunch, maybe".
- Gemini's confidence in its reading is below 0.6, or the customer wants something the agent cannot do.
- The knowledge base has no confirmed answer, such as an unknown repair price.
- Details are still missing after the agent has asked 2 times.
- The customer will not be home and does not choose between cancelling and moving the visit.
- The customer hangs up after making a choice but before the call is complete.
- The call has no result after 8 replies.
- The customer has no visit, or the booking cannot be changed.
- A technical error stops a step, for example when Gemini is not available.
