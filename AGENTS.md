# CRITICAL RULES - MUST FOLLOW

A Python 3.12 project: LangGraph agents, Gemini, PostgreSQL, MongoDB, Chroma and a Streamlit
console. `README.md` explains the setup and the structure.

## RESPONSES

- Keep responses concise and to the point - unless the user asks otherwise
- Report results honestly: say what was tested, what failed and what was not checked

## PLANNING MODE

- Always ask clarifying questions
- Never assume design, tech stack or features
- Use deep-dive sub-agents to assist with research
- Use deep-dive sub-agents to review the different aspects of your plan before presenting to the user

## CHANGE / EDIT MODE

- Never implement features yourself when possible - use sub-agents!
- Identify changes from the plan that can be implemented in parallel, and use sub-agents to implement the features efficiently
- When using sub-agents to implement features, act as a coordinator only
- Use the best model for the task - premium models for complex tasks (like coding) and mid-tier models for simpler tasks, like documentation
- After completing features (large or small), always run `ruff check .`, `ruff format --check .` and `mypy`
- Keep it simple: plain names, small functions, no layers the project does not need

## SECRETS

- Do not access, read or print the `.env` file. Whenever you add or change a variable, add it to `.env.example`
- Never put keys, passwords or connection strings in code, logs, traces or commits
- Do not make LangSmith traces public or push to a remote unless the user asks

## HOW THE AGENT MUST BEHAVE

- The LLM only interprets what the customer said. Python rules make the decisions, and PostgreSQL enforces them
- Danger words and do-not-call requests are checked in Python before the LLM
- Never invent a price, a time or a customer detail. If it is not known, hand over to a person
- Change bookings only through `app/services/scheduling.py`, so a technician can never be booked twice
- Save MongoDB documents through the outbox (`app/db/outbox.py`), never directly from a graph node

## DATABASE SCHEMA CHANGES

- The schema is `app/db/schema.sql`. After changing it, run `python -m scripts.init_db --test`, then `python -m scripts.init_db`
- That only creates what is missing. To change an existing table, add an `ALTER TABLE` that is safe to run twice
- `python -m scripts.init_db --reset` deletes the demo data. Ask before running it
- Only touch the `shramii` and `shramii_test` databases

## TESTING

- Never assume your changes simply work, always test!
- `python -m pytest` runs the offline tests. They use the `shramii_test` databases
- `python -m pytest -m live` calls real Gemini and uses quota. Run it after changing a prompt, extraction or RAG
- `python -m scripts.run_test_cases` runs the 8 assignment cases and rewrites `outputs/test_report.md`
- After changing the graph, run `python -m scripts.export_diagram`

## UI DESIGN

- Always follow the UI design system when creating or reviewing components or pages.
- Check changes at 1440 px and 420 px with `streamlit run ui/_gallery.py`
- Design System: @DESIGN.md
