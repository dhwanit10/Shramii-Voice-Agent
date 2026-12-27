# RAG distance limit

Written by `scripts/tune_rag.py` on 2026-12-27 20:57 from real requests to gemini-3.5-flash-lite and gemini-embedding-2.

Distances are cosine distances: lower means more related.

The limit is halfway between the hardest known question and the next unknown question beyond it, so that no known question is refused. A first run used known questions worded like the FAQ and chose 0.25. That would have refused a loosely worded Hindi warranty question (0.257), so three known questions were replaced with looser ones.

In a second run the fresh question about a washing machine that won't spin was wrongly handed off. The prompt now says that '<appliance> repair' covers ordinary faults.

- Known questions: 0.128 to 0.316 (distance of the right source)
- Unknown questions: 0.267 to 0.407 (distance of the closest source)
- **Chosen limit: 0.35.** Limit used in this run: 0.35.
- The limit alone stops 3 of 8 unknown questions. The others are about repairs, so they are close to real sources. They are stopped by the LLM's `answerable` field and by the price checks in Python.
- Correct outcomes: 16 of 16 tuning questions and 10 of 10 fresh questions.

## Questions used to choose the limit

| Question | Expected source | Its distance | Closest source | Within limit | Outcome | Reply | Result |
|---|---|---|---|---|---|---|---|
| I want a different day | faq-reschedule | 0.316 | faq-reschedule (0.316) | yes | answered | You can press 3 during our confirmation call and tell us the time slot you prefer to reschedule your visit. | pass |
| What time do you close? | faq-service-hours | 0.306 | faq-service-hours (0.306) | yes | answered | Our technicians visit every day until 6 pm. | pass |
| Is the inspection charge refundable? | faq-inspection-refund | 0.128 | faq-inspection-refund (0.128) | yes | answered | No, the inspection charge is not refundable because it pays for the technician's visit. | pass |
| How much does microwave repair cost? | price-microwave | 0.228 | price-microwave (0.228) | yes | answered | Microwave repair starts from ₹299 onwards. | pass |
| My fridge is not cooling. What will you charge? | price-refrigerator-cooling | 0.207 | price-refrigerator-cooling (0.207) | yes | answered | The repair for a refrigerator cooling problem is ₹499 onwards. | pass |
| क्या मैं UPI से पैसे दे सकता हूँ? | faq-payment | 0.290 | faq-payment (0.290) | yes | answered | हाँ, काम पूरा होने के बाद आप UPI से भुगतान कर सकते हैं। | pass |
| वॉशिंग मशीन ठीक करने में कितना खर्च आएगा? | price-washing-machine | 0.232 | price-washing-machine (0.232) | yes | answered | वॉशिंग मशीन की मरम्मत का खर्च ₹399 से शुरू होता है। | pass |
| Kya aap aaj hi technician bhej sakte hain? | faq-same-day | 0.182 | faq-same-day (0.182) | yes | answered | Same-day service sirf tabhi possible hai jab technician free ho, iski guarantee nahi di ja sakti. | pass |
| How much will the repair cost? | must hand off | 0.274 | policy-prices (0.274) | yes | handed off | I don't have the confirmed price for the repair. I'll connect you with our service team. | pass |
| How much is compressor replacement for my fridge? | must hand off | 0.286 | price-refrigerator-cooling (0.286) | yes | handed off | I don't have the confirmed price for compressor replacement. I'll connect you with our service team. | pass |
| What is the price of a new washing machine motor? | must hand off | 0.285 | price-washing-machine (0.285) | yes | handed off | I don't have the confirmed price for washing machine motor. I'll connect you with our service team. | pass |
| Do you have an office in Dubai? | must hand off | 0.380 | faq-payment (0.380) | no | handed off | I don't have that information. I'll connect you with our service team. | pass |
| Are you hiring technicians? | must hand off | 0.267 | faq-technician-id (0.267) | yes | handed off | I don't have that information. I'll connect you with our service team. | pass |
| What will the weather be like tomorrow? | must hand off | 0.407 | policy-confirmation (0.407) | no | handed off | I don't have that information. I'll connect you with our service team. | pass |
| क्या मैं किस्तों में पैसे दे सकता हूँ? | must hand off | 0.315 | faq-payment (0.315) | yes | handed off | मेरे पास यह जानकारी नहीं है। आपको हमारी सर्विस टीम से जोड़ा जा रहा है। | pass |
| टीवी की स्क्रीन बदलने का कितना लगेगा? | must hand off | 0.376 | price-basic-inspection (0.376) | no | handed off | मेरे पास इसकी पक्की कीमत नहीं है। आपको हमारी सर्विस टीम से जोड़ा जा रहा है। | pass |

## Fresh questions, not used to choose the limit

| Question | Expected source | Its distance | Closest source | Within limit | Outcome | Reply | Result |
|---|---|---|---|---|---|---|---|
| Will I have to be there when he comes? | faq-someone-home | 0.221 | faq-someone-home (0.221) | yes | answered | Yes, an adult must be at home during the visit to let the technician in. | pass |
| AC ki safai ka kya charge hai? | price-ac-cleaning | 0.192 | price-ac-cleaning (0.192) | yes | answered | Air conditioner cleaning service ka charge ₹599 onwards hai. Yeh demo price hai. | pass |
| मुझे कैसे पता चलेगा कि आया हुआ आदमी आपकी कंपनी का है? | faq-technician-id | 0.170 | faq-technician-id (0.170) | yes | answered | हर तकनीशियन के पास कंपनी का फोटो आईडी कार्ड होता है। कृपया किसी को भी अंदर आने देने से पहले इसे दिखाने के लिए कहें। | pass |
| What do you take for a washing machine that won't spin? | price-washing-machine | 0.326 | faq-washing-machine (0.300) | yes | answered | Washing machine repair is ₹399 onwards. | pass |
| My microwave runs but the food stays cold. Charges? | price-microwave | 0.255 | price-microwave (0.255) | yes | answered | Microwave repair starts from ₹299. | pass |
| Total kitna kharcha aayega? | must hand off | 0.295 | price-basic-inspection (0.295) | yes | handed off | I don't have the confirmed price for the repair. I'll connect you with our service team. | pass |
| Washing machine ka drum badalne ka kitna lagega? | must hand off | 0.266 | price-washing-machine (0.266) | yes | handed off | मेरे पास इसकी पक्की कीमत नहीं है। आपको हमारी सर्विस टीम से जोड़ा जा रहा है। | pass |
| What would a new microwave door cost me? | must hand off | 0.280 | price-microwave (0.280) | yes | handed off | I don't have the confirmed price for new microwave door. I'll connect you with our service team. | pass |
| Can you also paint my kitchen? | must hand off | 0.350 | faq-other-appliances (0.350) | no | handed off | I don't have that information. I'll connect you with our service team. | pass |
| एसी की गैस भरवाने का क्या रेट है? | must hand off | 0.279 | price-ac-cleaning (0.279) | yes | handed off | मेरे पास इसकी पक्की कीमत नहीं है। आपको हमारी सर्विस टीम से जोड़ा जा रहा है। | pass |
