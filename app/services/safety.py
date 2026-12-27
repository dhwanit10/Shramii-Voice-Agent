"""Keyword checks that run before the LLM, so safety still works when Gemini is down.

They cover English, Hinglish and Hindi. The two checks lean in opposite directions:
- Danger: a false alarm is fine, because a person will look at it. A missed danger is not.
- Do not call: must be certain, because it blocks the customer. Anything doubtful, such as
  "don't call before 10", returns False and is left to the LLM.
"""

import re
import unicodedata

SAFETY_MESSAGE = (
    "This could be dangerous. If it is safe to do so, switch off the power at the mains. "
    "Keep away from the appliance and do not touch it. I am alerting a person from our team now."
)
SAFETY_MESSAGE_HINDI = (
    "यह खतरनाक हो सकता है। अगर सुरक्षित हो, तो मेन स्विच से बिजली बंद कर दें। "
    "उपकरण से दूर रहें और उसे न छुएँ। हमारी टीम के एक व्यक्ति को अभी सूचना दी जा रही है।"
)

# Python's \b does not treat Hindi vowel signs as letters, so words need their own edges.
# Without this, आग (fire) would also match the start of आगे (ahead).
_LETTER = r"[\w\u0900-\u0963\u0966-\u097f]"
_START = rf"(?<!{_LETTER})"
_END = rf"(?!{_LETTER})"


def _any_of(*patterns: str) -> re.Pattern[str]:
    """Match any of the patterns, but only as whole words."""
    return re.compile(f"{_START}(?:{'|'.join(patterns)}){_END}")


_DANGER = _any_of(
    # English
    r"burn(?:ing|t|ed|s)?",
    r"smok(?:e|es|ing|y)",
    r"fumes?",
    r"(?:on |caught |catch(?:es|ing)? )?fire",
    r"flames?",
    r"spark(?:s|ed|ing|le|les|ling)?",
    r"shock(?:s|ed|ing)?",
    r"electrocut\w*",
    r"short[ -]?circuit\w*",
    r"explo(?:de|des|ded|ding|sion)",
    r"blast(?:ed)?",
    r"melt(?:s|ed|ing)?",
    r"(?:get|gets|getting|got|feel|feels|feeling|felt|gives?|giving|gave) (?:an? )?"
    r"(?:mild |small )?(?:electric )?current",
    r"gas(?: \w+){0,3} (?:leak\w*|smell\w*|badb[ou]o?\w*|nikal\w*|ris)",
    r"(?:leak\w*|smell\w*|badb[ou]o?) (?:\w+ ){0,3}gas",
    # Hinglish. "jal" also means water, so it needs a word such as "gaya" after it.
    r"jal(?:ne|i|a|e|ta|ti)? ?(?:ki |ke |jaisi |si )*"
    r"(?:bad ?b[ou]o?|smell|b[ou]o?|gandh|mah?ek|mehak)",
    r"(?<!nahi )(?<!nahin )jal (?:ga[iy]\w*|gye|gyi|rah?[aei]|rhi|rha|chuk\w*|uth\w*)",
    r"jal(?:ne|i) (?:lag\w*|hui|huyi)",
    r"dh?u+w?a+n?",
    r"aa?g (?:lag\w*|pakad\w*|nikal\w*|ki|hai|dikh\w*)",
    r"ch?in[gn]a?a?r(?:i|ee|iya+n?|iyo+n?)",
    r"jh?atk[ae]",
    r"(?:current|curent|karr?[ae]nt) (?:(?!nah)\w+ )?"
    r"(?:lag\w*|maa?r\w*|aa? ?(?:rah?[aei]|rha|rhi)|aata|aati|chho?d\w*|deta|de rah?a)",
    r"(?:bijli|bijlee) (?:ka |ke |ki )?(?:jh?atk\w*|lag\w*)",
    r"(?:phat|fat) ?(?:ga[iy]\w*|raha|jayega)",
    r"pigh?al\w*",
    # Hindi, after normalise() has simplified the spelling
    r"जल(?:ने|ी|ा|े)?(?: हुई| हुआ)?(?: की| के| जैसी| सी)* (?:बदबू|बू|गंध|महक|स्मेल)",
    r"(?<!नहीं )(?<!नही )जल (?:गय|गई|रह|चुक|उठ)[\u0900-\u097f]*",
    r"जल(?:ने|ी|ा) (?:लग[\u0900-\u097f]*|हुई|हुआ)",
    r"धुं?(?:आ|वा)ं?",
    r"स्मोक",
    r"बर्निंग",
    r"आग",
    r"फायर",
    r"चिं?न?गारि?ी?(?:या|यां|यों)?",
    r"स्पार्क(?:िंग)?",
    r"शॉक",
    r"झटक[ाे]",
    r"(?:करंट|करेंट|करन्ट) (?:(?!नह)[\u0900-\u097f]+ )?"
    r"(?:लग|मार|आ रह|आता|आती|छोड|दे रह)[\u0900-\u097f]*",
    r"बिजली (?:लग|मार)[\u0900-\u097f]*",
    r"शॉर्ट ?सर्किट",
    r"(?:फट|ब्लास्ट|धमाका)(?: [\u0900-\u097f]+)?",
    r"पिघल[\u0900-\u097f]*",
    r"गैस(?: [\u0900-\u097f]+){0,3} (?:लीक|रिस|बदबू|गंध|स्मेल|निकल)[\u0900-\u097f]*",
    r"(?:लीक|बदबू|गंध|स्मेल) (?:[\u0900-\u097f]+ ){0,3}गैस",
    r"(?:damkal|दमकल) (?:ko |को )?(?:bula|bhej|बुला|भेज)[\w\u0900-\u097f]*",
)

# Landmarks that contain a danger word. Only the phrase itself is ignored, so "smoke near the fire
# station" is still danger. "Call the fire brigade" is not a landmark, so it is danger too.
_FIRE_BRIGADE = r"(?:fire brig\w*|फायर ब्रि?गेड)"
_BESIDE = (
    r"(?:office|station|building|quarters?|colony|road|chowk|near|side"
    r"|(?:(?:ke|ki|ka) )?(?:pass?|paas|sa+mne|pee?che|pichh?e|bagal|najdee?k|nazdee?k)"
    r"|(?:(?:के|की|का) )?(?:पास|सामने|पीछे|बगल|नजदीक)|ऑफिस|दफ्तर|स्टेशन|रोड|चौक|कॉलोनी)"
)
_FIRE_PLACE = _any_of(
    r"(?<!on )(?<!caught )(?<!call )(?<!call the )"
    r"fire (?:station|department|office)(?! (?:ko|bula\w*)\b)",
    rf"{_FIRE_BRIGADE} {_BESIDE}",
    rf"(?:near|beside|behind|opposite|opp|next to|in front of|landmark(?: is| hai)?)"
    rf"(?: the| a)? {_FIRE_BRIGADE}",
    r"फायर (?:स्टेशन|ऑफिस|दफ्तर)(?! (?:को|बुला))",
)

# "phat gaya" means both burst and torn. Only things that are harmless when they burst or tear are
# ignored. "pipe phat gaya" alone stays danger, because it could be a gas pipe.
_HARMLESS_TEAR = _any_of(
    r"(?:(?:pa+ni|water|drain\w*) (?:k[ai] |wal[ai] )?(?:pipe|hose|nali)|kapd[ae]|rubber|gasket)"
    r" (?:phat|fat) ?(?:ga[iy]\w*|raha|jayega)",
    r"(?:(?:पानी|वॉटर|वाटर|ड्रेन) (?:का |की |वाला |वाली )?(?:पाइप|नली)|कपडे|कपडा|रबर|गैस्केट)"
    r" फट(?: [\u0900-\u097f]+)?",
)
_GAS = _any_of("gas", "गैस")

# --- Do not call -----------------------------------------------------------------------------

_NEVER = r"(?:do ?n[o']?t|do not|never)(?: you)?(?: ever)?"
_ON_THIS_NUMBER = r"(?: (?:on|at) (?:this|my) (?:number|phone))?"
_CALL_ME = rf"(?:call|phone|ring|contact)(?: me| us| here)?{_ON_THIS_NUMBER}"

_HI_CALL = r"(?:call|kall|phone|fone)"
_HI_DO = r"(?:karo|kro|karna|krna|kare|karen|karein|kariye\w*|kijiye\w*|kijie\w*|kijiega|lagana)"
_HI_FOREVER = (
    r"(?:dobara|dubara|dobaara|phir(?: se)?|fir(?: se)?|kabhi(?: bhi)?|aage se|aainda|ab se"
    r"|aaj ke baad|iske baad)"
)
_DEV_CALL = r"(?:कॉल|काल|फोन)"
_DEV_DO = r"(?:करो|करना|करे|करें|करिए|करिये|करिएगा|कीजिए|कीजिये|कीजिएगा|किजिए|लगाना)"
_DEV_FOREVER = r"(?:दोबारा|दुबारा|फिर(?: से)?|कभी(?: भी)?|आगे से|आइंदा|अब से|आज के बाद|इसके बाद)"

_CALL_LIST = r"(?:your|the|this) (?:call |calling |phone |contact )?(?:list|database|records)"

# These clearly mean "never again".
_STOP_FOREVER = _any_of(
    rf"{_NEVER} {_CALL_ME} (?:again|any ?more|ever|any longer|in (?:the )?future)",
    rf"(?<!you )(?<!they )never (?:ever )?{_CALL_ME}",
    rf"(?:stop|quit) (?:calling|phoning|ringing|contacting)(?: me| us)?{_ON_THIS_NUMBER}",
    r"(?:do ?n[o']?t|do not) want (?:any ?more |any |these |your |more )(?:phone )?calls",
    r"(?:do ?n[o']?t|do not) want (?:you to (?:ever )?call me|to be called)(?: again| any ?more)",
    r"no more (?:phone )?calls",
    r"(?:remove|delete) my (?:phone )?number",
    rf"(?:remove me from|take me off) {_CALL_LIST}",
    rf"{_HI_FOREVER} (?:\w+ ){{0,3}}{_HI_CALL} (?:mat|na|naa|nahi|nahin) {_HI_DO}",
    rf"{_HI_CALL} {_HI_FOREVER} (?:mat|na|naa|nahi|nahin) {_HI_DO}",
    rf"{_HI_CALL} (?:karna|karne|krna) (?:band|bandh) (?:kar\w*|kr\w*)",
    r"mera number (?:hata|delete|remove)(?: \w+)?",
    rf"{_DEV_FOREVER} (?:[\u0900-\u097f]+ ){{0,3}}{_DEV_CALL} (?:मत|ना|न|नहीं|नही) {_DEV_DO}",
    rf"{_DEV_CALL} {_DEV_FOREVER} (?:मत|ना|न|नहीं|नही) {_DEV_DO}",
    rf"{_DEV_CALL} (?:करना|करने) (?:बंद|बन्द) कर[\u0900-\u097f]*",
    r"मेरा नंबर (?:हटा|डिलीट)[\u0900-\u097f]*(?: [\u0900-\u097f]+)?",
)

# "Don't call me" is only clear when it is the whole reply. "Don't call me, just come at 10"
# or "don't call me before 10" mean something else.
_POLITE = r"(?:(?:please|pls|plz|kindly|no|ok|okay|sir|madam|bhai|ji|hai|कृपया|प्लीज|जी|है) ?)*"
_STOP_SHORT = re.compile(
    rf"{_POLITE}(?:"
    rf"{_NEVER} {_CALL_ME}"
    rf"|(?:(?:mujhe|mujhko|hame|humein|is number (?:pe|par)) )?{_HI_CALL} (?:mat|na) {_HI_DO}"
    rf"|(?:(?:मुझे|मुझको|हमें|हमे|इस नंबर पर) )?{_DEV_CALL} (?:मत|ना|न) {_DEV_DO}"
    rf") ?{_POLITE}"
)

# A time, a condition or another person in the same part means it is not a full opt-out.
_LIMIT = _any_of(
    r"before|until|till|unless|after|during|between|when|while|if|now|tonight|today|tomorrow",
    r"morning|afternoon|evening|night|noon|weekends?|\d+ ?(?:am|pm)?|but|repeatedly|baa?r baa?r",
    r"pah?ele|baad|abhi|aaj|kal|raat|subah?|dopah?ar|shaa?m|baje|tak|jab|agar|warna",
    r"पहले|बाद|अभी|आज|कल|रात|सुबह|दोपहर|शाम|बजे|तक|जब|अगर|बार बार",
    r"(?!mujh|hum|ham|mere )\w+ ko (?:\w+ )?(?:call|phone|fone)",
    r"(?!मुझ|हम)[\u0900-\u097f]+ को (?:[\u0900-\u097f]+ )?(?:कॉल|काल|फोन)",
)
_FOREVER_WORDS = _any_of(_HI_FOREVER, _DEV_FOREVER)
_PARTS = re.compile(r"[.,;:!?।|\n]+|\s-+\s|\b(?:and|aur|because|kyunki)\b|\sऔर\s|\sक्योंकि\s")


def is_danger(text: str) -> bool:
    """True if the customer may be describing burning, smoke, sparks, shock, fire or a gas leak."""
    # Punctuation is kept here, so "There is a fire. Station Road" is not read as "fire station".
    text = _FIRE_PLACE.sub(" ", " ".join(normalise(text).split()))
    if not _GAS.search(text):
        text = _HARMLESS_TEAR.sub(" ", text)
    return _DANGER.search(_words(text)) is not None


def is_do_not_call(text: str) -> bool:
    """True only if the customer clearly asks never to be called again."""
    if _STOP_SHORT.fullmatch(_words(text)):
        return True

    # "Don't call me again and again" is a complaint, not an opt-out.
    simplified = re.sub(r"\b(again|over) and \1\b", "repeatedly", normalise(text))
    for part in _PARTS.split(simplified):
        words = " ".join(part.split())
        # "aaj ke baad" (after today) contains a time word but means forever, so remove it first.
        without_forever = " ".join(_FOREVER_WORDS.sub(" ", words).split())
        if _STOP_FOREVER.search(words) and not _LIMIT.search(without_forever):
            return True
    return False


def safety_message(text: str) -> str:
    """Return the safety message in the language the customer is using."""
    return SAFETY_MESSAGE_HINDI if is_hindi(text) else SAFETY_MESSAGE


_HINGLISH_WORDS = _any_of(
    r"hai|hain|nahi|nahin|mera|meri|mere|mujhe|kya|kitna|kitne|kitni|raha|rahi|ka|ki|ke|se|mein"
    r"|aur|aap|kab|kaise|chahiye|gaya|gayi|karo|karna|karte|ho|hoga|lagega|lagta"
)


def is_hindi(text: str) -> bool:
    """True for Hindi script, or for at least two common Hindi words in English letters."""
    if re.search(r"[\u0900-\u097f]", text):
        return True
    return len(_HINGLISH_WORDS.findall(_words(text))) >= 2


def normalise(text: str) -> str:
    """Make spelling variants equal: letter case, curly quotes and optional Hindi marks."""
    text = unicodedata.normalize("NFC", text).lower().replace("’", "'").replace("‘", "'")
    text = text.replace("\u093c", "")  # The dot in फ़ोन, which many people leave out.
    text = text.replace("\u0901", "\u0902")  # धुआँ and धुआं
    return re.sub(r"[\u200b-\u200d]", "", text)


def _words(text: str) -> str:
    """Normalised text with punctuation removed and single spaces."""
    return " ".join(re.sub(r"[^\w\s'\u0900-\u0963\u0966-\u097f]", " ", normalise(text)).split())
