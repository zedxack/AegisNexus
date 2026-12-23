"""An assistant's answer as a person would read it aloud: numbers, percents, dates, server names and
technical words written out in Uzbek letters. The voice skips every sign that it does not know."""

import re

_ONES = ("", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz")
_TENS = ("", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson",
         "to'qson")  # fmt: skip
_GROUPS = ("", "ming", "million", "milliard", "trillion")
_PARTS = {1: "o'ndan", 2: "yuzdan", 3: "mingdan"}
_MONTHS = (
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
)  # fmt: skip
_UNITS = {
    "%": "foiz", "ms": "millisekund", "s": "soniya", "kb": "kilobayt", "mb": "megabayt",
    "gb": "gigabayt", "tb": "terabayt", "kib": "kilobayt", "mib": "megabayt", "gib": "gigabayt",
}  # fmt: skip
_WORDS = {
    "alert": "alert", "api": "ey pi ay", "backend": "bekend", "cpu": "si pi yu",
    "critical": "kritik", "dashboard": "deshbord", "db": "di bi", "disk": "disk", "dns": "di en es",
    "down": "daun", "file": "fayl", "firing": "yonib turgan", "full": "to'la", "high": "xay",
    "http": "ha te te pe", "https": "ha te te pe es", "kill": "kil", "load": "loud",
    "mail": "meyl", "memory": "xotira", "nginx": "enjiniks", "offline": "oflayn",
    "online": "onlayn", "playbook": "pleybuk", "postgresql": "postgres", "ram": "ram",
    "resolved": "hal bo'lgan", "restart": "restart", "service": "servis", "sql": "es kyu el",
    "ssh": "es es eych", "swap": "svop", "utc": "yu ti si", "warn": "vorning",
    "warning": "vorning", "web": "veb",
}  # fmt: skip
_LETTERS = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ("ey bi si di i ef ji eych ay jey key el em en ou pi kyu ar es ti yu "
     "vi dablyu iks vay zed").split(),
    strict=True,
))  # fmt: skip
_APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ‘’′ʹ`´", "'"))


def number(n: int) -> str:
    if n == 0:
        return "nol"
    words: list[str] = []
    for i in range(len(_GROUPS) - 1, -1, -1):
        part = n // 1000**i % 1000
        if not part:
            continue
        if part >= 100:
            words += ["" if part < 200 else _ONES[part // 100], "yuz"]
        words += [_TENS[part // 10 % 10], _ONES[part % 10], _GROUPS[i]]
    return " ".join(w for w in words if w)


def ordinal(n: int) -> str:
    word = number(n)
    return word + ("nchi" if word[-1] in "aeiou" else "inchi")


def _decimal(m: re.Match[str]) -> str:
    whole, part = m[1], m[2]
    if len(part) not in _PARTS or not int(part):
        return number(int(whole)) + ("" if not int(part) else " butun " + _digits(part))
    return f"{number(int(whole))} butun {_PARTS[len(part)]} {number(int(part))}"


def _digits(text: str) -> str:
    """ "01" as "nol bir", "42" as "qirq ikki": how people say the number in a server's name."""
    zeros = len(text) - len(text.lstrip("0"))
    rest = text[zeros:]
    return " ".join(["nol"] * zeros + ([number(int(rest))] if rest else []))


def _date(m: re.Match[str]) -> str:
    month, day = int(m[2]), int(m[3])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return m[0]
    return f"{ordinal(day)} {_MONTHS[month - 1]}"


def _word(m: re.Match[str]) -> str:
    word = m[0]
    if known := _WORDS.get(word.lower()):
        return known
    if word.isupper() and 2 <= len(word) <= 5 and "'" not in word:
        return " ".join(_LETTERS[c] for c in word.lower())
    return word


_STEPS = (
    (re.compile(r"\[[dk]\d+\]"), ""),  # citations are for the eye
    (re.compile(r"[*`#]+"), ""),
    (re.compile(r"\s*\(i[0-9a-f]{6}\)|\bi(?=[a-f]*\d)[0-9a-f]{6}\b"), ""),  # incident ids: too
    (re.compile(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)[\d:.]*(?:Z|[+-]\d\d:?\d\d)?"), r"\1 \2"),
    (re.compile(r"\b(\d\d)\.(\d\d)\.(\d{4})\b"), r"\3-\2-\1"),
    (re.compile(r"\b(\d{4})-(\d\d)-(\d\d)(?!\d)"), _date),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), lambda m: m[0].replace(".", " nuqta ")),
    (re.compile(r"\b(\d\d?):(\d\d)(?::\d\d)?\b"),
     lambda m: f"{number(int(m[1]))} {_digits(m[2]) if int(m[2]) else 'nol nol'}"),
    (re.compile(r"\b([A-Za-z]{2,})-(\d{1,4})\b"), lambda m: f"{m[1]} {_digits(m[2])}"),  # web-01
    (re.compile(r"(?<=[A-Za-z])(?=\d)"), " "),  # load1
    (re.compile(r"(?<![\d.,])(\d{1,3}(?: \d{3})+)(?![\d.,])"), lambda m: m[1].replace(" ", "")),
    (re.compile(r"(\d)\s?(%|(?:ms|s|[kmgt]i?b)\b)", re.IGNORECASE),
     lambda m: f"{m[1]} {_UNITS[m[2].lower()]}"),
    (re.compile(r"\b(\d+)[.,](\d+)\b"), _decimal),
    (re.compile(r"\b(\d+)-(?=[a-z])"), lambda m: ordinal(int(m[1])) + " "),  # 3-band
    (re.compile(r"\d{1,15}"), lambda m: number(int(m[0]))),
    (re.compile(r"\s*->\s*|\s*[()]\s*|\s*→\s*"), ", "),
    (re.compile(r"[_/|=<>+~]+"), " "),
    (re.compile(r"[A-Za-z][A-Za-z']*"), _word),
    (re.compile(r"\s+([,.;:!?])"), r"\1"),
    (re.compile(r"([,;:])[\s,;:]*(?=[,;:.!?])"), ""),
    (re.compile(r"[ \t]+"), " "),
)  # fmt: skip


def spoken(text: str) -> str:
    text = text.translate(_APOSTROPHES)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-–•]|\d+[.)])\s+", "", line)  # a list item is a sentence of its own
        for pattern, by in _STEPS:
            line = pattern.sub(by, line)
        line = line.strip(" ,;:")
        if line:
            lines.append(line if line[-1] in ".!?" else line + ".")
    return " ".join(lines)
