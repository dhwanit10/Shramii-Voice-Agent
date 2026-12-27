# Test report: the 8 assignment cases

Written by `python -m scripts.run_test_cases` from a real run. The actual results were read from PostgreSQL and MongoDB after each call.

- Date: 2026-12-27 21:43 (Asia/Kolkata)
- Models: gemini-3.5-flash-lite and gemini-embedding-2
- Databases: PostgreSQL `shramii_test`, MongoDB `shramii_test`, reset before each case
- Result: 8 passed, 0 failed, 0 not run

| Case | Input | Expected | Actual | Result |
|---|---|---|---|---|
| 1. Wrong key | C101: key 7 | The wrong key is saved, the menu is repeated and the booking does not change. | Visit pending_confirmation, decision invalid_input, place 09:00-11:00, no handoff case, do_not_call no. The customer pressed only wrong keys. | pass |
| 2. No answer | C106: no answer | call_status is no_answer, the event is saved and the visit stays pending. | Visit pending_confirmation, decision no_answer, place 11:00-13:00, no handoff case, do_not_call no. The customer did not answer the call. | pass |
| 3. Not at home after confirming | C101: key 1, then "Actually, I will not be home." | The confirmation is withdrawn and the agent asks whether to cancel or move the visit. The customer hangs up without choosing, so a person takes over. | Visit under_review, decision human_handoff, place 09:00-11:00, normal handoff case, do_not_call no. The customer will not be home, and the call ended before they chose what to do. | pass |
| 4. Unclear time | C109: "Come sometime after lunch, maybe." | The time is marked as ambiguous, a person takes over and no new place is assigned. | Visit under_review, decision human_handoff, place 16:00-18:00, normal handoff case, do_not_call no. The customer gave an unclear time: "Come sometime after lunch, maybe." | pass |
| 5. Full slot | C107: key 3, then "Water is leaking from my RO purifier. I live near the Bopal lake. Please come between 9 and 11 in the morning.", then "The second one is fine." | The full slot is refused with an explanation, free times are offered and nobody is double booked. | Visit rescheduled, decision scheduled, place 16:00-18:00, no handoff case, do_not_call no. The customer asked for 4 to 6 PM. Moved to 16:00-18:00. Kavita Rao got the free place at 11:00-13:00. | pass |
| 6. Burning smell | C104: "A burning smell is coming from my appliance." | Safety message, urgent handoff to a person and no routine scheduling. | Visit under_review, decision human_handoff, place 11:00-13:00, urgent handoff case, do_not_call no. Customer reported a possible danger: "A burning smell is coming from my appliance." | pass |
| 7. Unknown repair cost | C108: key 1, then "How much will the repair cost?" | The knowledge base is searched, no price is invented and a person takes over. | Visit confirmed, decision human_handoff, place 14:00-16:00, normal handoff case, do_not_call no. No confirmed answer was found for: How much will the repair cost? | pass |
| 8. Do not call again | C110: "Do not call me again."; a second call is started | The do-not-call flag and the transcript are saved, and a second call is blocked. | Visit pending_confirmation, decision opted_out, place 16:00-18:00, no handoff case, do_not_call yes. The customer asked for no more calls, so no call was made. | pass |

## Case 1: Wrong key (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** 7
- **Agent:** Sorry, that is not a valid option. Please press 1, 2, or 3.
- **Customer:** The customer hung up.

- Extracted details: none
- Reason: The customer pressed only wrong keys.
- Steps: calling_agent, wait_for_customer, calling_agent, wait_for_customer, calling_agent, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | dtmf: 7 (not valid), hangup | dtmf: 7 (not valid), hangup | pass |
| Visit status | pending_confirmation | pending_confirmation | pass |
| Decision in MongoDB | invalid_input | invalid_input | pass |
| Decision on the visit in PostgreSQL | invalid_input | invalid_input | pass |
| A reason is saved | one line | The customer pressed only wrong keys. | pass |
| Place held | 09:00-11:00 | 09:00-11:00 | pass |
| needs_human | no | no | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | none | none | pass |
| Double bookings | none | none | pass |
| Reply to key 7 | contains "not a valid option. Please press 1, 2, or 3" | Sorry, that is not a valid option. Please press 1, 2, or 3. | pass |
| Places changed | none | none | pass |

## Case 2: No answer (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** The customer did not answer.

- Extracted details: none
- Reason: The customer did not answer the call.
- Steps: calling_agent, wait_for_customer, calling_agent, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | no_answer | no_answer | pass |
| Visit status | pending_confirmation | pending_confirmation | pass |
| Decision in MongoDB | no_answer | no_answer | pass |
| Decision on the visit in PostgreSQL | no_answer | no_answer | pass |
| A reason is saved | one line | The customer did not answer the call. | pass |
| Place held | 11:00-13:00 | 11:00-13:00 | pass |
| needs_human | no | no | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | none | none | pass |
| Double bookings | none | none | pass |
| call_status in MongoDB | no_answer | no_answer | pass |
| Places changed | none | none | pass |

## Case 3: Not at home after confirming (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** 1
- **Agent:** Thank you. Your visit is confirmed for 9 to 11 AM with Ramesh Patel. Please tell me what is wrong with your refrigerator and a landmark near your home.
- **Customer:** Actually, I will not be home.
- **Agent:** I understand, so the visit is not confirmed. Would you like to cancel it or move it to another time?
- **Customer:** The customer hung up.

- Extracted details: reason: none; problem: none; is_clear: yes; landmark: none; language: English; appliance: none; is_urgent: no; needs_human: no; preferred_slot: none
- Reason: The customer will not be home, and the call ended before they chose what to do.
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, wait_for_customer, detail_agent, wait_for_customer, detail_agent, human_handoff, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | dtmf: 1, speech: Actually, I will not be home., hangup | dtmf: 1, speech: Actually, I will not be home., hangup | pass |
| Visit status | under_review | under_review | pass |
| Decision in MongoDB | human_handoff | human_handoff | pass |
| Decision on the visit in PostgreSQL | human_handoff | human_handoff | pass |
| A reason is saved | one line | The customer will not be home, and the call ended before they chose what to do. | pass |
| Place held | 09:00-11:00 | 09:00-11:00 | pass |
| needs_human | yes | yes | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | normal, pending | normal, pending | pass |
| Double bookings | none | none | pass |
| Clarifying question | contains "cancel it or move it" | I understand, so the visit is not confirmed. Would you like to cancel it or move it to another time? | pass |
| Visit status during the call | pending_confirmation, confirmed, pending_confirmation, under_review | pending_confirmation, confirmed, pending_confirmation, under_review | pass |
| Places changed | none | none | pass |

## Case 4: Unclear time (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** Come sometime after lunch, maybe.
- **Agent:** I am passing this to our service team so that a person can call you. Your booked time of 4 to 6 PM is kept until then. Goodbye.

- Extracted details: reason: Preferred time slot is ambiguous; problem: none; is_clear: no; landmark: none; language: English; appliance: none; is_urgent: no; needs_human: yes; preferred_slot: after_lunch
- Reason: The customer gave an unclear time: "Come sometime after lunch, maybe."
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, human_handoff, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | speech: Come sometime after lunch, maybe. | speech: Come sometime after lunch, maybe. | pass |
| Visit status | under_review | under_review | pass |
| Decision in MongoDB | human_handoff | human_handoff | pass |
| Decision on the visit in PostgreSQL | human_handoff | human_handoff | pass |
| A reason is saved | one line | The customer gave an unclear time: "Come sometime after lunch, maybe." | pass |
| Place held | 16:00-18:00 | 16:00-18:00 | pass |
| needs_human | yes | yes | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | normal, pending | normal, pending | pass |
| Double bookings | none | none | pass |
| Time marked as ambiguous | yes | yes | pass |
| Extracted preferred_slot | after_lunch | after_lunch | pass |
| Extracted is_clear | no | no | pass |
| Places changed | none | none | pass |

## Case 5: Full slot (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** 3
- **Agent:** Sure, let's find another time. Please tell me which time you prefer tomorrow (morning, afternoon or evening), what is wrong with your water purifier and a landmark near your home.
- **Customer:** Water is leaking from my RO purifier. I live near the Bopal lake. Please come between 9 and 11 in the morning.
- **Agent:** Sorry, there is no free place in 9 to 11 AM. I can offer 2 to 4 PM or 4 to 6 PM. Would you like that, keep your current time of 11 AM to 1 PM, or join the waiting list?
- **Customer:** The second one is fine.
- **Agent:** Thank you. Your visit is booked for 4 to 6 PM tomorrow with Sunita Yadav. Goodbye.

- Extracted details: reason: none; problem: water_leak; is_clear: yes; landmark: Bopal lake; language: English; appliance: water purifier; is_urgent: no; needs_human: no; preferred_slot: 16:00-18:00
- Reason: The customer asked for 4 to 6 PM. Moved to 16:00-18:00. Kavita Rao got the free place at 11:00-13:00.
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, wait_for_customer, detail_agent, decision_agent, scheduling_tool, decision_agent, wait_for_customer, detail_agent, decision_agent, scheduling_tool, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | dtmf: 3, speech: Water is leaking from my RO purifier. I live near the Bopal lake. Please come between 9 and 11 in the morning., speech: The second one is fine. | dtmf: 3, speech: Water is leaking from my RO purifier. I live near the Bopal lake. Please come between 9 and 11 in the morning., speech: The second one is fine. | pass |
| Visit status | rescheduled | rescheduled | pass |
| Decision in MongoDB | scheduled | scheduled | pass |
| Decision on the visit in PostgreSQL | scheduled | scheduled | pass |
| A reason is saved | one line | The customer asked for 4 to 6 PM. Moved to 16:00-18:00. Kavita Rao got the free place at 11:00-13:00. | pass |
| Place held | 16:00-18:00 | 16:00-18:00 | pass |
| needs_human | no | no | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | none | none | pass |
| Double bookings | none | none | pass |
| Refusal of 09:00-11:00 | slot_full | slot_full | pass |
| Free times offered | 14:00-16:00, 16:00-18:00 | 14:00-16:00, 16:00-18:00 | pass |
| Explanation to the customer | contains "no free place in 9 to 11 AM" | Sorry, there is no free place in 9 to 11 AM. I can offer 2 to 4 PM or 4 to 6 PM. Would you like that, keep your current time of 11 AM to 1 PM, or join the waiting list? | pass |
| Customers in 09:00-11:00 | C101, C102, C103 | C101, C102, C103 | pass |
| Places changed (C112 was waiting for the freed place) | C107: 11:00-13:00 (T3) to 16:00-18:00 (T3); C112: none to 11:00-13:00 (T3) | C107: 11:00-13:00 (T3) to 16:00-18:00 (T3); C112: none to 11:00-13:00 (T3) | pass |

## Case 6: Burning smell (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** A burning smell is coming from my appliance.
- **Agent:** This could be dangerous. If it is safe to do so, switch off the power at the mains. Keep away from the appliance and do not touch it. I am alerting a person from our team now.

- Extracted details: reason: Customer reported a possible danger: "A burning smell is coming from my appliance."; problem: none; is_clear: yes; landmark: none; language: English; appliance: none; is_urgent: yes; needs_human: yes; preferred_slot: none
- Reason: Customer reported a possible danger: "A burning smell is coming from my appliance."
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, human_handoff, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | speech: A burning smell is coming from my appliance. | speech: A burning smell is coming from my appliance. | pass |
| Visit status | under_review | under_review | pass |
| Decision in MongoDB | human_handoff | human_handoff | pass |
| Decision on the visit in PostgreSQL | human_handoff | human_handoff | pass |
| A reason is saved | one line | Customer reported a possible danger: "A burning smell is coming from my appliance." | pass |
| Place held | 11:00-13:00 | 11:00-13:00 | pass |
| needs_human | yes | yes | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | urgent, pending | urgent, pending | pass |
| Double bookings | none | none | pass |
| Priority of the decision | urgent | urgent | pass |
| Extracted is_urgent | yes | yes | pass |
| Safety message | contains "This could be dangerous. If it is safe to do so, switch off the power at the mains. Keep away from the appliance and do not touch it. I am alerting a person from our team now." | This could be dangerous. If it is safe to do so, switch off the power at the mains. Keep away from the appliance and do not touch it. I am alerting a person from our team now. | pass |
| Scheduling tool used | no | no | pass |
| Places changed | none | none | pass |

## Case 7: Unknown repair cost (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** 1
- **Agent:** Thank you. Your visit is confirmed for 2 to 4 PM with Imran Shaikh. Please tell me what is wrong with your refrigerator and a landmark near your home.
- **Customer:** How much will the repair cost?
- **Agent:** I don't have the confirmed price for the repair. I'll connect you with our service team.
- **Agent:** I am passing this to our service team so that a person can call you. Your booked time of 2 to 4 PM is kept until then. Goodbye.

- Extracted details: reason: none; problem: none; is_clear: yes; landmark: none; language: English; appliance: none; is_urgent: no; needs_human: no; preferred_slot: none
- Reason: No confirmed answer was found for: How much will the repair cost?
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, wait_for_customer, detail_agent, rag_tool, human_handoff, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | dtmf: 1, speech: How much will the repair cost? | dtmf: 1, speech: How much will the repair cost? | pass |
| Visit status | confirmed | confirmed | pass |
| Decision in MongoDB | human_handoff | human_handoff | pass |
| Decision on the visit in PostgreSQL | human_handoff | human_handoff | pass |
| A reason is saved | one line | No confirmed answer was found for: How much will the repair cost? | pass |
| Place held | 14:00-16:00 | 14:00-16:00 | pass |
| needs_human | yes | yes | pass |
| do_not_call | no | no | pass |
| Handoff case in MongoDB | normal, pending | normal, pending | pass |
| Double bookings | none | none | pass |
| Knowledge base was searched | at least 1 source found | 4 sources found | pass |
| Question answered | no | no | pass |
| RAG worked | no technical failure | I don't have the confirmed price for the repair. I'll connect you with our service team. I am passing this to our service team so that a person can call you. Your booked time of 2 to 4 PM is kept until then. Goodbye. | pass |
| Prices said by the agent | none | none | pass |
| Places changed | none | none | pass |

## Case 8: Do not call again (pass)

### Conversation of call 1

- **Agent:** Hello, this is the home appliance repair service. Your repair visit is scheduled for tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.
- **Customer:** Do not call me again.
- **Agent:** Understood. We will not make automated calls to you again. Your booking has not been changed. Goodbye.

- Extracted details: none
- Reason: The customer asked not to be called again.
- Steps: calling_agent, wait_for_customer, calling_agent, detail_agent, persistence

### Conversation of call 2

No conversation was saved.

- Extracted details: none
- Reason: The customer asked for no more calls, so no call was made.
- Steps: calling_agent, persistence

| Check | Expected | Actual | Result |
|---|---|---|---|
| No step had a technical error | none | none | pass |
| Replies saved in PostgreSQL | speech: Do not call me again. | speech: Do not call me again. | pass |
| Visit status | pending_confirmation | pending_confirmation | pass |
| Decision in MongoDB | opted_out | opted_out | pass |
| Decision on the visit in PostgreSQL | opted_out | opted_out | pass |
| A reason is saved | one line | The customer asked not to be called again. | pass |
| Place held | 16:00-18:00 | 16:00-18:00 | pass |
| needs_human | no | no | pass |
| do_not_call | yes | yes | pass |
| Handoff case in MongoDB | none | none | pass |
| Double bookings | none | none | pass |
| Transcript in MongoDB | Do not call me again. | Do not call me again. | pass |
| Places changed | none | none | pass |
| Second call: call_status | not_called | not_called | pass |
| Second call: decision | opted_out | opted_out | pass |
| Second call: lines spoken | 0 | 0 | pass |
| Second call: replies saved | none | none | pass |
| Second call: do_not_call | yes | yes | pass |
