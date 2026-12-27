# Demo script (about 3 minutes)

## Before recording

1. Set `GOOGLE_API_KEY`, `LANGSMITH_API_KEY` and `LANGSMITH_TRACING=true` in `.env`.
2. Start the app: `python -m streamlit run ui/main.py`.
3. Open every page once, because the first load is slow: **Dashboard**, **Call a customer**, **Call everyone**, **Schedule**, **Cases for a person**, **Ask a question**, **Call logs**.
4. On **Ask a question**, click **What are your working hours?**, then **Ask**. This builds the search index.
5. Record the two traces: run `python -m scripts.record_traces`. Then open both private links from `outputs/langsmith_traces.md` and keep each in a browser tab. They are named `Successful call C101 ...` and `Failed call C108 ...`.
6. Reset: in the sidebar, click **Reset demo data**, then **Delete and reset**. The traces stay in LangSmith.
7. Prepare a terminal with these two commands typed but not run.

   Local PostgreSQL and Atlas (the first asks for your password; a SQL tool and Compass work too):

   ```powershell
   psql -h localhost -U postgres -d shramii -f sql/tomorrow_schedule.sql
   ```

   In `mongosh` connected to Atlas, run `use shramii`, then type:

   ```javascript
   db.human_handoff_cases.find({}).sort({ priority: -1, created_at: 1 })
   ```

   With Docker instead:

   ```powershell
   Get-Content sql/tomorrow_schedule.sql | docker compose exec -T postgres psql -U postgres -d shramii
   docker compose exec mongo mongosh shramii --quiet --eval "db.human_handoff_cases.find({}).sort({ priority: -1, created_at: 1 })"
   ```

8. Go to **Dashboard**. Waiting for Gemini can be cut from the video.

## 0:00–0:20 Dashboard

**Click:** **Dashboard**. Point at the figures and the places board.

**Say:** "This agent confirms tomorrow's repair visits by simulated phone calls. All data is mock. There are ten visits, three technicians and four waiting customers. Two places are free."

## 0:20–0:50 A successful confirmation

**Click:**
1. **Call a customer**. In **Customer**, choose **Aarav Mehta (C101)**.
2. **Start call**, then the key **1 Confirm**.
3. In **What the customer says**, type `My fridge is not cooling properly. The house is near Navrangpura bus stand.` and click **Send reply**.
4. Point at **Decision** and **Repair details**.

**Say:** "Aarav presses 1, then describes the problem in plain words. Gemini turns that into structured JSON. Fixed rules, not the model, decide the booking. The decision is Scheduled, with Ramesh Patel from 9 to 11."

## 0:50–1:20 Cancellation and waiting list

**Click:**
1. In **Customer**, choose **Priya Sharma (C102)**.
2. **Start call**, then **2 Cancel**.
3. Point at the reason in **Decision**.

**Say:** "Priya cancels. In the same database transaction, the freed 9 o'clock place goes to Deepak Chauhan, who waited longest for it. Deepak is marked not confirmed yet, because nobody has called them."

## 1:20–1:50 Burning smell

**Click:**
1. In **Customer**, choose **Neha Verma (C104)**.
2. **Start call**, then **1 Confirm**.
3. Type `A burning smell is coming from my washing machine.` and click **Send reply**.

**Say:** "A keyword check catches danger before the AI is called. The customer gets a short safety message. No routine booking is made. The visit is held, and an urgent case goes to a person."

## 1:50–2:20 Unknown price (RAG)

**Click:**
1. In **Customer**, choose **Anjali Nair (C108)**.
2. **Start call**, then **1 Confirm**.
3. Type `How much does compressor replacement cost?` and click **Send reply**.
4. Point at the agent's answer and **Decision**.

**Say:** "The question goes to a search over our FAQ, price list and policies. Compressor replacement is not in the price list, so the agent gives no price. It does not borrow the fridge repair price. The visit stays confirmed, and a person will follow up."

## 2:20–2:40 Schedule and database records

**Click:**
1. **Schedule**. Point at Deepak Chauhan in the 9 to 11 column and the **Waiting list**.
2. **Cases for a person**. Neha is first because the case is urgent, then Anjali.
3. Switch to the terminal and run the two commands.

**Say:** "PostgreSQL holds bookings, and unique indexes stop a slot being booked twice. This SQL lists tomorrow by technician. MongoDB holds transcripts, extracted JSON and decisions. This query finds the cases sent to a person."

## 2:40–3:00 Traces and workflow

**Click:** Switch to the LangSmith tab `Successful call C101 ...`, open its steps, then show `Failed call C108 ...`.

**Say:** "These traces come from a scripted run I did earlier. The first ends with a technician assigned. The second searches, finds no price and hands over. LangGraph connects the calling, detail and decision agents, pausing for each reply and saving its state."
