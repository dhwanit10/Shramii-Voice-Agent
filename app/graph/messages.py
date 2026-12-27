"""Everything the agent can say, in English and Hindi. Answers from the RAG tool are separate."""

from collections.abc import Sequence

HINDI = "Hindi"

# key: (English, Hindi)
TEXTS: dict[str, tuple[str, str]] = {
    "greeting": (
        "Hello, this is the home appliance repair service. Your repair visit is scheduled for "
        "tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule.",
        "नमस्ते, यह होम अप्लायंस रिपेयर सर्विस है। आपकी रिपेयर विज़िट कल के लिए तय है। "
        "पुष्टि के लिए 1, रद्द करने के लिए 2, या समय बदलने के लिए 3 दबाएँ।",
    ),
    "menu_again": (
        "Would you like to keep tomorrow's visit? Press 1 to confirm, 2 to cancel, or 3 to "
        "reschedule.",
        "क्या आप कल की विज़िट रखना चाहते हैं? पुष्टि के लिए 1, रद्द करने के लिए 2, या समय बदलने के लिए 3 दबाएँ।",
    ),
    "wrong_key": (
        "Sorry, that is not a valid option. Please press 1, 2, or 3.",
        "माफ़ कीजिए, यह विकल्प सही नहीं है। कृपया 1, 2 या 3 दबाएँ।",
    ),
    "wrong_key_goodbye": (
        "Sorry, that is not a valid option. Your visit has not been changed. Goodbye.",
        "माफ़ कीजिए, यह विकल्प सही नहीं है। आपकी विज़िट में कोई बदलाव नहीं हुआ है। धन्यवाद।",
    ),
    "confirmed": (
        "Thank you. Your visit is confirmed for {slot} with {technician}.",
        "धन्यवाद। आपकी विज़िट {slot} के लिए पक्की है। टेक्नीशियन {technician} आएँगे।",
    ),
    "new_time": ("Sure, let's find another time.", "ज़रूर, हम दूसरा समय देखते हैं।"),
    "still_need": ("Thank you. I need a little more.", "धन्यवाद। मुझे थोड़ी और जानकारी चाहिए।"),
    "ask_details": ("Please tell me {items}.", "कृपया बताएँ: {items}।"),
    "problem": ("what is wrong with your {appliance}", "उपकरण में क्या समस्या है"),
    "landmark": ("a landmark near your home", "आपके घर के पास का कोई लैंडमार्क"),
    "preferred_slot": (
        "which time you prefer tomorrow (morning, afternoon or evening)",
        "कल कौन सा समय ठीक रहेगा (सुबह, दोपहर या शाम)",
    ),
    "ask_choice": (
        "I understand, so the visit is not confirmed. Would you like to cancel it or move it to "
        "another time?",
        "ठीक है, विज़िट अभी पक्की नहीं है। आप इसे रद्द करना चाहते हैं या इसका समय बदलना चाहते हैं?",
    ),
    "offer": (
        "Sorry, there is no free place in {wanted}. I can offer {slots}. Would you like that, "
        "keep your current time of {current}, or join the waiting list?",
        "माफ़ कीजिए, {wanted} में जगह खाली नहीं है। {slots} में जगह है। क्या यह ठीक है, या आप "
        "अपना अभी का समय {current} रखना चाहेंगे, या वेटिंग लिस्ट में आना चाहेंगे?",
    ),
    "nothing_free": (
        "Sorry, there is no free place in {wanted}, and no other time is free. Would you like to "
        "keep your current time of {current}, or join the waiting list?",
        "माफ़ कीजिए, {wanted} में जगह खाली नहीं है और कोई दूसरा समय भी खाली नहीं है। आप अपना अभी का "
        "समय {current} रखना चाहेंगे, या वेटिंग लिस्ट में आना चाहेंगे?",
    ),
    "scheduled": (
        "Thank you. Your visit is booked for {slot} tomorrow with {technician}. Goodbye.",
        "धन्यवाद। आपकी विज़िट कल {slot} के लिए बुक है। टेक्नीशियन {technician} आएँगे। नमस्ते।",
    ),
    "cancelled": (
        "Your visit is cancelled. Thank you for telling us. Goodbye.",
        "आपकी विज़िट रद्द कर दी गई है। बताने के लिए धन्यवाद। नमस्ते।",
    ),
    "waiting_list": (
        "You are on the waiting list for {wanted}, and your old time was released. No technician "
        "will come unless a place becomes free. Goodbye.",
        "आप {wanted} की वेटिंग लिस्ट में हैं और आपका पुराना समय छोड़ दिया गया है। जगह खाली होने पर "
        "ही टेक्नीशियन आएँगे। नमस्ते।",
    ),
    "opted_out": (
        "Understood. We will not make automated calls to you again. Your booking has not been "
        "changed. Goodbye.",
        "ठीक है। अब आपको हमारी ओर से ऑटोमैटिक कॉल नहीं आएगी। आपकी बुकिंग में कोई बदलाव नहीं हुआ है। नमस्ते।",
    ),
    "handoff": (
        "I am passing this to our service team so that a person can call you. Your booked time of "
        "{slot} is kept until then. Goodbye.",
        "मैं यह जानकारी हमारी सर्विस टीम को भेज रही हूँ, ताकि कोई व्यक्ति आपको कॉल कर सके। तब तक "
        "आपका {slot} का समय सुरक्षित है। नमस्ते।",
    ),
    "handoff_no_place": (
        "I am passing this to our service team so that a person can call you. Goodbye.",
        "मैं यह जानकारी हमारी सर्विस टीम को भेज रही हूँ, ताकि कोई व्यक्ति आपको कॉल कर सके। नमस्ते।",
    ),
    "technical_problem": (
        "Sorry, something went wrong on our side. Please contact our service team directly.",
        "माफ़ कीजिए, हमारी तरफ़ कुछ गड़बड़ हो गई है। कृपया सीधे हमारी सर्विस टीम से संपर्क करें।",
    ),
    # A customer whose visit cannot be confirmed in an automated call
    "already_cancelled": (
        "Hello, this is the home appliance repair service. Your visit is cancelled, so there is "
        "nothing to confirm. Goodbye.",
        "",
    ),
    "already_under_review": (
        "Hello, this is the home appliance repair service. Your visit is waiting for a person in "
        "our team to look at it, so I cannot change it now. Goodbye.",
        "",
    ),
    "already_waiting": (
        "Hello, this is the home appliance repair service. You are on the waiting list for "
        "{wanted}. No place is free yet, so there is no visit to confirm. Goodbye.",
        "",
    ),
}

# How a slot or slot word is spoken
TIMES: dict[str, tuple[str, str]] = {
    "09:00-11:00": ("9 to 11 AM", "सुबह 9 से 11 बजे"),
    "11:00-13:00": ("11 AM to 1 PM", "सुबह 11 से दोपहर 1 बजे"),
    "14:00-16:00": ("2 to 4 PM", "दोपहर 2 से 4 बजे"),
    "16:00-18:00": ("4 to 6 PM", "शाम 4 से 6 बजे"),
    "morning": ("the morning", "सुबह"),
    "afternoon": ("the afternoon", "दोपहर"),
    "evening": ("the evening", "शाम"),
    "any": ("the whole day", "पूरे दिन"),
}


def say(key: str, language: str, **values: str) -> str:
    english, hindi = TEXTS[key]
    text = hindi if language == HINDI and hindi else english
    return text.format(**values)


def spoken_time(slot: str | None, language: str) -> str:
    if slot not in TIMES:
        return slot or ""
    english, hindi = TIMES[slot]
    return hindi if language == HINDI else english


def join_words(words: Sequence[str], language: str, last: str = "and") -> str:
    """Join as "a, b and c". Hindi uses और for "and" and या for "or"."""
    if len(words) < 2:
        return "".join(words)
    link = {"and": "और", "or": "या"}[last] if language == HINDI else last
    return f"{', '.join(words[:-1])} {link} {words[-1]}"


def ask_for_details(missing: Sequence[str], appliance: str | None, language: str) -> str:
    items = [say(field, language, appliance=appliance or "appliance") for field in missing]
    return say("ask_details", language, items=join_words(items, language))
