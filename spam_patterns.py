"""Readable phrase rules with Unicode cleanup and explicit word-prefix matching."""

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache


logger = logging.getLogger(__name__)

# Extra conditions are deliberately combined with textual groups, never used alone.
CONTACT_ACTION = re.compile(
    r"(?<!\w)(?:(?:на|от)?пиш(?:и|ите|ете|ить)(?!\w)|(?:на)?печат(?:ай|айте)(?!\w)|писать(?!\w)|писати(?!\w)|отправ\w*|присыл\w*|став\w*|"
    r"жд\w*|жду|обращ\w*|приглаша\w*|подробност\w*|детал\w*|расскаж\w*|объясн\w*)")
PRIVATE_DESTINATION = re.compile(
    r"(?<!\w)(?:л[\s.]*с\.?|(?:в|у)\s+(?:личн\w*|личк\w*|приват\w*|особист\w*|со?общени\w*|пп))(?!\w)|@\w{4,}")
RESPONSE_PROMPT = re.compile(r"(?<!\w)(?:на)?пиш\w*.{0,35}(?:плюс|\+|старт)")
# Attached digits 0/6 become о/б during normalization; retain their numeric role.
PAY_NUMBER = r"[\dб][\dоб]*(?:[\s.,–—-]+[\dб][\dоб]*)*"
PAY_VALUE = (rf"{PAY_NUMBER}\s*"
             r"(?:тыс\w*\.?\s*)?(?:к(?!\w)|р(?!\w)|руб\w*|дол\w*|us[dд]|eur|зелен\w*|грн(?!\w)|грив\w*)")
PAY_AMOUNT = rf"(?<!\w){PAY_VALUE}"
# normalize_text maps the Latin e in EUR to Cyrillic е.
EURO_DAILY_PAY = re.compile(rf"(?<!\w){PAY_NUMBER}\s*(?:€|еur|евро)\s*(?:/\s*|(?:в|за)\s+)день(?!\w)")
PAY_PERIOD = (r"(?<!\w)(?:в|за|кажд\w*|/)?\s*"
              r"(?:день|дн[яе]\w*|сутк\w*|недел\w*|месяц\w*|смен\w*|час\w*|ежеднев\w*|еженедел\w*)")
PERIODIC_PAY = re.compile(rf"(?:{PAY_AMOUNT}.{{0,35}}?{PAY_PERIOD}|{PAY_PERIOD}.{{0,35}}?{PAY_AMOUNT})")
# For generic offers, do not interpret '8к шагов в день' as daily income.
ADJACENT_PERIODIC_PAY = re.compile(
    rf"(?:{PAY_AMOUNT}\s*{PAY_PERIOD}(?!\w)|"
    rf"{PAY_PERIOD}(?!\w)\s*[:—–-]?\s*(?:(?:от|до)\s+)?{PAY_AMOUNT})")
PAYMENT_AMOUNT = re.compile(PAY_AMOUNT)
# Short job ads often omit the currency; accept bare amounts only in a pay phrase.
BARE_CASH = r"[0-9]{1,3}(?: [0-9]{3})+|[0-9]{3,7}"
TASK_AMOUNT = rf"(?:{PAY_VALUE}|(?:{BARE_CASH})(?![\w.,:%]|\s*(?:бал|очк|шаг|кадр)\w*))"
TASK_PAYMENT = re.compile(
    rf"(?<!\w)(?<!не )(?:плачу|заплачу|выплачу|оплата)\s*[:—–-]?\s*(?:(?:от|до|по)\s*)?{TASK_AMOUNT}"
    rf"|(?<![\w.,:]){TASK_AMOUNT}\s+(?:(?:плачу|заплачу|выплачу)(?!\w)|в конце(?!\w))"
    r"|(?<!\w)(?<!не )(?:(?:заплачу|выплачу)(?=\s*(?:[.!;,]|$))"
    r"|(?:оплачу|заплачу за)\s+(?:эту\s+)?(?:работу|задачу)(?!\w))")
DAILY_CASH = re.compile(rf"(?<![\w.,:]){TASK_AMOUNT}\s+(?:в|за)\s+день(?!\w)")
CASH_LOAN = re.compile(rf"(?<!\w)(?<!не )дам\s+в\s+долг\s+(?:(?:от|до)\s*)?{TASK_AMOUNT}")
SAMPLE_WEIGHT_LISTING = re.compile(r"(?<!\w)веса\s+по\s+[0-9]+[.,][0-9]+(?![\w.,])")
BRIEF_CASH_TASK = re.compile(
    rf"(?<![\w.,:]){TASK_AMOUNT}\s+за\s+(?:[1-9]|[1-5][0-9]|60)\s+мин(?:ут(?:у|ы)?)?(?!\w)")
UNDERAGE_OFFER = re.compile(
    r"^[^\w]*(?:переспать|секс)\s+с\s+[^|]{1,100}?"
    r"(?<!\w)(?:(?:от|с|до)\s+(?:[1-9]|1[0-7])|(?:[1-9]|1[0-7])\s*[-–—]\s*(?:1[0-9]|2[0-9]))"
    r"\s+(?:лет|года|год)(?!\w)")
PAYMENT_COMMITMENT = re.compile(
    r"(?<!\w)(?<!не )(?:готова?\s+(?:заплатить|оплатить)|заплачу\s+за\s+монтаж)(?!\w)")
SHORT_WORK_DURATION = re.compile(
    r"(?<!\w)работ[ауы]\s+(?:на\s+)?(?:[1-3](?:\s*[-–—]\s*[1-3])?\s+час(?:а|ов)?|пару\s+часов)(?!\w)")
# Only a direct offer at the start, not a question or a report about an ad.
DIRECT_JOB_OFFER = re.compile(
    r"^[^\w]*(?:(?:я|мы)\s+)?(?:дам|дадим|даю|даем|предлагаю|предлагаем)\s+"
    r"(?:вам\s+)?(?:работу|подработку)(?!\w)")
# In normalized words, attached digits 0 and 6 may become Cyrillic о and б.
SAMPLE_WEIGHT = r"[\dоб]+(?:\s*[.,]\s*[\dоб]+)?\s*(?:г(?:р(?:ам(?:а|ов|ы)?)?)?|g)(?!\w)"
DIRECT_SAMPLE_OFFER = re.compile(
    r"^[^\w]*(?:есть|имеется|дам|даю|раздаю|предлагаю)\s+"
    r"(?:бесплатн\w*\s+)?(?:проба|пробу|пробы|пробник\w*)(?!\w)\s*"
    rf"(?:(?:на|по|весом)\s+)?{SAMPLE_WEIGHT}")
SAMPLE_ADDRESS_OFFER = re.compile(
    r"^[^\w]*(?:(?:привет(?:ствую)?|здравствуй(?:те)?|добрый день)[^\w]+)?"
    r"(?:есть|имеются|дам|даю|предоставлю)\s+(?:актуальн\w*\s+)?"
    rf"адрес\w*\s+(?:на|для)\s+(?:пробу|пробы|пробник\w*)\s*{SAMPLE_WEIGHT}")
FEATURES = {"private_contact", "contact_prompt", "payment_amount", "periodic_pay",
            "adjacent_periodic_pay", "direct_job_offer", "direct_sample_offer",
            "offer_amount_before_help", "short_work_duration", "payment_commitment",
            "explicit_payment_offer", "euro_daily_pay", "task_payment", "daily_cash",
            "cash_loan_offer", "underage_offer", "sample_weight_listing", "brief_cash_task"}


def has_feature(text: str, name: str) -> bool:
    if name == "private_contact":
        return bool((CONTACT_ACTION.search(text) and PRIVATE_DESTINATION.search(text))
                    or RESPONSE_PROMPT.search(text))
    if name == "periodic_pay":
        return bool(PERIODIC_PAY.search(text))
    if name == "contact_prompt":
        return bool(CONTACT_ACTION.search(text))
    if name == "payment_amount":
        return bool(PAYMENT_AMOUNT.search(text))
    if name == "payment_commitment":
        return bool(PAYMENT_COMMITMENT.search(text))
    if name in {"offer_amount_before_help", "explicit_payment_offer"}:
        offer, offer_for_help = compile_payment_offers()
        return bool((offer_for_help if name == "offer_amount_before_help" else offer).search(text))
    if name == "euro_daily_pay":
        return bool(EURO_DAILY_PAY.search(text))
    if name == "task_payment":
        return bool(TASK_PAYMENT.search(text))
    if name == "daily_cash":
        return bool(DAILY_CASH.search(text))
    if name == "cash_loan_offer":
        return bool(CASH_LOAN.search(text))
    if name == "underage_offer":
        return bool(UNDERAGE_OFFER.search(text))
    if name == "sample_weight_listing":
        return bool(SAMPLE_WEIGHT_LISTING.search(text))
    if name == "brief_cash_task":
        return bool(BRIEF_CASH_TASK.search(text))
    if name == "short_work_duration":
        return bool(SHORT_WORK_DURATION.search(text))
    if name == "adjacent_periodic_pay":
        return bool(ADJACENT_PERIODIC_PAY.search(text))
    if name == "direct_job_offer":
        return bool(DIRECT_JOB_OFFER.search(text))
    if name == "direct_sample_offer":
        match = DIRECT_SAMPLE_OFFER.match(text)
        address_match = SAMPLE_ADDRESS_OFFER.match(text) if not match else None
        match = match or address_match
        if not match:
            return False
        tail = re.sub(r"^[^\w]+", "", text[match.end():])
        # A specified material (e.g. a lab sample) is not a generic sample ad.
        return (not tail or bool(CONTACT_ACTION.match(tail) and has_feature(tail, "private_contact"))
                or bool(address_match and re.match(
                    r"(?:предоставлю\s+с\s+удовольствием\s+)?запись\s+тут(?!\w)", tail)))
    raise ValueError(f"Unknown spam feature: {name}")
# Compare visual lookalikes in the matcher only; never rewrite original messages.
LOOKALIKES = str.maketrans({
    "a": "а", "c": "с", "e": "е", "o": "о", "p": "р", "x": "х",
    "y": "у", "k": "к", "m": "м", "t": "т", "b": "в", "h": "н",
    "α": "а", "ο": "о", "ρ": "р", "κ": "к", "χ": "х", "ε": "е",
    "і": "и", "ї": "и", "i": "и", "ё": "е",
})


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(char for char in text if unicodedata.category(char) not in {"Cf", "Mn"})
    text = text.translate(LOOKALIKES)

    def clean_word(match):
        word = match.group()
        if any(char.isalpha() for char in word):
            word = word.translate(str.maketrans({"0": "о", "6": "б"}))
            word = re.sub(r"([а-яіїєґ])\1+", r"\1", word)
        return word

    text = re.sub(r"\w+", clean_word, text)
    return " ".join(text.split())


UKRAINIAN_WORDS = frozenset("""
привіт вітаю дякую перепрошую шукаю шукаємо потрібен потрібна потрібні потрібно
маю маєш маємо мають якщо тоді щоб також треба немає можеш допомога
допоможіть всім сьогодні щоденні щодня заняття програмування програміст
програміста розробник розробники розробляю завдання задачі рішення навчання
працюю працюємо працювати пишіть деталі подробиці бажання гарантуємо виплати
віддалено повідомлення повідомленнях особисті цей ця ці цього який яка які
мене звати важливі вік каналі посилання портфоліо приєднуйтесь
запрошую оголошення учасники українською поясніть покажіть зробити зробив
зробила зможу зможете досвід досвіду знання знаєте чому єдине
професія професії професію навчаємо навчати роботі вхідні чаті відсоток
премії щотижня підтримка першого
тобі років запрошуємо посаду комунікацій населенням опрацьовувати звернення
середній дохід виплачуємо техніку надаємо початок роботи безпечному просторі
після можливість кожні місяці днів відпустки
кошти пропонуємо грошові позики всій від термін напишіть дізнатися умови
отримати платежів
""".split())
LANGUAGE_STOP_WORDS = frozenset("""
на за до по для не но это что как то да или без от про при об же бы ну
""".split())


def is_ukrainian_text(text: str) -> bool:
    """Conservative posting-language heuristic; never classify a person or country."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    # Programming examples and URLs do not establish a posting language.
    text = re.sub(r"```.*?```|`[^`]*`|https?://\S+|@\w+", " ", text, flags=re.DOTALL)
    words = [word for word in re.findall(r"[^\W\d_]+", text)
             if len(word) >= 2 and word not in LANGUAGE_STOP_WORDS]
    if len(words) < 3:
        return False
    hits = [word for word in words if word in UKRAINIAN_WORDS]
    # No ban for an isolated letter, surname, country or one repeated word.
    if len(set(hits)) >= 2 and len(hits) / len(words) >= 0.5:
        return True
    # Unseen inflections can still carry strong language evidence. Require many
    # different words, lexical support and substantial coverage, not one letter.
    marked_words = {word for word in words if any(char in "іїєґ" for char in word)}
    evidence_count = sum(word in UKRAINIAN_WORDS or word in marked_words for word in words)
    return (len(marked_words) >= 5 and len(set(hits)) >= 3
            and evidence_count / len(words) >= 0.4)


@lru_cache(maxsize=1024)
def compile_pattern(pattern: str) -> re.Pattern:
    normalized = normalize_text(pattern)
    tokens = []
    for token in normalized.split():
        prefix = token.endswith("*")
        word = token[:-1] if prefix else token
        if not word or "*" in word:
            raise ValueError(f"Use '*' only at the end of a word: {pattern!r}")
        # A known keyword may have spaces between its letters: п о д р а б о т к а.
        tokens.append(r"\s*".join(re.escape(char) for char in word)
                      + (r"\w*" if prefix else ""))
    if not tokens:
        raise ValueError("An empty spam pattern is not allowed")
    expression = r"[\s,;:!?.—–-]+".join(tokens)
    if normalized[0].isalnum():
        expression = r"(?<!\w)" + expression
    if normalized[-1].isalnum() or normalized.endswith("*"):
        expression += r"(?!\w)"
    return re.compile(expression)


@lru_cache(maxsize=1)
def compile_payment_offers() -> tuple[re.Pattern, re.Pattern]:
    verbs = "|".join(compile_pattern(word).pattern for word in
                     ("подкину", "подкинем", "подкин*", "закину", "закинем",
                      "заплачу", "заплатим", "выплачу", "выплатим"))
    # Allow glued qualifiers only next to a payment verb, not in arbitrary words.
    amount = rf"(?:(?:от|до)\s+)?(?:(?:от|до)\s*)?{PAY_VALUE}"
    offer = rf"(?<!не )(?:{verbs})\s+{amount}"
    reason = compile_pattern("за помощь").pattern
    return re.compile(offer), re.compile(rf"(?:{offer}\s+{reason}|{reason}\s+{offer})")


def find_pattern(text: str, patterns) -> str | None:
    normalized = normalize_text(text)
    for pattern in patterns:
        if pattern == "language:uk":
            if is_ukrainian_text(text):
                return pattern
        elif compile_pattern(pattern).search(normalized):
            return pattern
    return None


@dataclass(frozen=True)
class SpamRule:
    name: str
    groups: tuple[tuple[str, ...], ...]
    features: tuple[str, ...] = ()
    ban_newcomer: bool = False


def load_spam_rules(path="spam_rules.json") -> list[SpamRule]:
    try:
        with open(path, encoding="utf-8-sig") as file:
            entries = json.load(file)
    except FileNotFoundError:
        logger.warning("Файл %s не найден: составные правила антиспама отключены", path)
        return []
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected a list of rules")
    rules = []
    names = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: each rule must be an object")
        name, groups = entry.get("name"), entry.get("all")
        features = entry.get("features", [])
        ban_newcomer = entry.get("ban_newcomer", False)
        if not isinstance(name, str) or not name or name in names:
            raise ValueError(f"{path}: rule names must be unique, non-empty strings")
        if not isinstance(ban_newcomer, bool):
            raise ValueError(f"{path}: {name}: ban_newcomer must be a boolean")
        if (not isinstance(features, list) or not all(isinstance(item, str) and item in FEATURES for item in features)
                or len(set(features)) != len(features)):
            raise ValueError(f"{path}: {name}: invalid or duplicate feature")
        if not isinstance(groups, list) or not groups or len(groups) + len(features) < 2:
            raise ValueError(f"{path}: {name}: at least two conditions are required")
        for group in groups:
            if not isinstance(group, list) or not group:
                raise ValueError(f"{path}: {name}: empty or invalid group")
            for pattern in group:
                if not isinstance(pattern, str):
                    raise ValueError(f"{path}: {name}: patterns must be strings")
                compile_pattern(pattern)
        rules.append(SpamRule(name, tuple(tuple(group) for group in groups), tuple(features), ban_newcomer))
        names.add(name)
    logger.info("Загружено %s составных правил антиспама из %s", len(rules), path)
    return rules


def find_spam_rule(text: str, rules, *, ban_newcomer_only: bool = False) -> str | None:
    # A list of alternatives must not combine clues from unrelated entries.
    # A single pipe in a regular post can simply separate its heading and body.
    parts = text.split("|") if text.count("|") >= 2 or text.lstrip().startswith("{") else (text,)
    segments = tuple(filter(None, map(normalize_text, parts)))
    for rule in rules:
        if ban_newcomer_only and not rule.ban_newcomer:
            continue
        if any(all(any(compile_pattern(pattern).search(segment) for pattern in group)
                   for group in rule.groups) and all(has_feature(segment, name) for name in rule.features)
               for segment in segments):
            return rule.name
    return None
