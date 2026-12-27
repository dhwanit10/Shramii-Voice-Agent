"""Safety keywords: danger and "do not call me again". No LLM and no database."""

import pytest

from app.services import safety

DANGER = [
    "A burning smell is coming from my appliance.",
    "There's SMOKE coming out of the back!",
    "It is sparking when I plug it in",
    "I got an electric shock from the fridge",
    "I feel a mild current when I touch the door",
    "The microwave caught fire",
    "I think there is a gas leak",
    "I can smell gas in the kitchen",
    "Fridge se jalne ki badbu aa rahi hai",
    "jalne ki badboo aa rhi hai machine se",
    "Machine se dhuan nikal raha hai",
    "dhua nikal rha h",
    "Switch se chingari nikli",
    "Washing machine chhune par current lag raha hai",
    "geyser me karant aa raha hai",
    "bijli ka jhatka laga mujhe",
    "wire jal gaya hai",
    "TV mein aag lag gayi",
    "gas leak ho rahi hai",
    "फ्रिज से जलने की बदबू आ रही है",
    "मशीन से धुआँ निकल रहा है",
    "मशीन से धुआं निकल रहा है",
    "प्लग से चिंगारी निकल रही है",
    "छूने पर करंट लगता है",
    "मुझे बिजली का झटका लगा",
    "माइक्रोवेव में आग लग गई।",
    "गैस लीक हो रही है",
    "तार जल गया है",
    # A landmark does not hide a real danger
    "There is smoke in my kitchen, I live near the fire station",
    "There is a fire, call the fire brigade",
    "There is a fire. Station Road, house 4",
    "Call the fire brigade!",
    "Fire station ko phone karo",
    "fire brigade bulao jaldi",
    "Fire station ke paas ghar hai, machine se dhuan aa raha hai",
    "फायर स्टेशन के पास घर है, फ्रिज में आग लग गई",
    "फायर ब्रिगेड को बुलाओ",
    "दमकल बुलाओ",
    # Bursting is dangerous unless it is clearly harmless
    "cylinder phat gaya",
    "compressor phat gaya hai",
    "pipe phat gaya",
    "gas ka pipe phat gaya",
    "paani ka pipe phat gaya aur gas ki smell aa rahi hai",
    "paani ka pipe phat gaya aur switch se current lag raha hai",
    "सिलेंडर फट गया",
    "कंप्रेसर फट गया है",
]

NOT_DANGER = [
    "Fridge mein cooling nahi ho rahi hai. Mera ghar railway station ke paas hai.",
    "Come sometime after lunch, maybe.",
    "Actually, I will not be home.",
    "I want to keep my current booking",
    "The gas stove burner is not my problem, the geyser is",
    "Please come a little earlier, aage wali gali mein",
    "Machine se paani leak ho raha hai, jal bhar gaya",
    "current nahi aa raha hai",
    "display ki light nahi jal rahi",
    "मेरा घर मंदिर के आगे है",
    "फ्रिज ठंडा नहीं कर रहा है",
    "बिजली आ रही है पर टीवी चालू नहीं हो रहा",
    "My house is opposite the fire station",
    "The landmark is Fire Station, Paldi",
    "It is next to the fire brigade office",
    "I live near the fire brigade",
    "Mera ghar fire station ke paas hai",
    "fire brigade ke saamne wali gali",
    "Landmark fire brigade chowk",
    "मेरा घर फायर स्टेशन के पास है",
    "फ़ायर ब्रिगेड के सामने",
    "दमकल केंद्र के पीछे",
    "washing machine ka paani ka pipe phat gaya",
    "The drain pipe phat gaya hai",
    "machine mein kapde phat gaye",
    "पानी का पाइप फट गया है",
    "मशीन में कपड़े फट गए",
    "1",
    "",
]

DO_NOT_CALL = [
    "Do not call me again.",
    "Don’t ever call me again!",
    "dont call me anymore",
    "Please don't call me.",
    "Stop calling me",
    "Never call me again, I am not interested",
    "Please remove my number",
    "Take me off your calling list",
    "I don't want any more calls",
    "I will be out tomorrow. Do not call me again.",
    "Cancel my visit and don't call me again",
    "Mujhe dobara call mat karna",
    "mujhe phir se phone mat karo",
    "mujhe call mat karo please",
    "aaj ke baad call mat karna",
    "call karna band karo",
    "मुझे दोबारा कॉल मत करना।",
    "मुझे फिर से फ़ोन मत करो",
    "मुझे कॉल मत कीजिए",
    "कॉल करना बंद करो",
]

MAY_CALL = [
    "Call me before coming",
    "Please call me again tomorrow",
    "Don't call before 10, come in the afternoon",
    "Don't call me before 10. Come in the afternoon.",
    "Do not call me again before 10 am",
    "Don't call me now, I am in a meeting",
    "Don't call, just come at 10",
    "Don't call me again and again, once is enough",
    "Don't forget to call me",
    "Why don't you call me tomorrow",
    "You never call me on time",
    "Remove me from tomorrow's visit",
    "Remove me from the waiting list",
    "10 baje se pehle call mat karna, dopahar mein aana",
    "Aane se pehle call karna",
    "Abhi call mat karo, main office mein hoon",
    "raat ko phone mat karna",
    "mere husband ko dobara call mat karna, mujhe karna",
    "Aapne dobara call nahi kiya",
    "call karna mat bhoolna",
    "आने से पहले कॉल करना",
    "10 बजे से पहले कॉल मत करना, दोपहर में आना",
    "अभी फोन मत करो",
    "मुझे कल फिर से कॉल करना",
    "",
]


@pytest.mark.parametrize("text", DANGER)
def test_danger_is_found(text: str) -> None:
    assert safety.is_danger(text)


@pytest.mark.parametrize("text", NOT_DANGER)
def test_normal_replies_are_not_danger(text: str) -> None:
    assert not safety.is_danger(text)


@pytest.mark.parametrize("text", DO_NOT_CALL)
def test_do_not_call_is_found(text: str) -> None:
    assert safety.is_do_not_call(text)


@pytest.mark.parametrize("text", MAY_CALL)
def test_other_call_requests_are_not_an_opt_out(text: str) -> None:
    assert not safety.is_do_not_call(text)


def test_safety_message_matches_the_customers_language() -> None:
    assert "mains" in safety.safety_message("There is smoke")
    assert safety.safety_message("मशीन से धुआँ निकल रहा है") == safety.SAFETY_MESSAGE_HINDI
    assert safety.safety_message("Machine se dhuan nikal raha hai") == safety.SAFETY_MESSAGE_HINDI
