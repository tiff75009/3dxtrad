import re

from moteur import compact


SPRITE = re.compile(r'<sprite name="[A-Za-z0-9_-]{1,120}">')
COLOR_NAMES = {
    "black": "#000000", "blue": "#0000ff", "green": "#008000", "orange": "#ffa500",
    "purple": "#800080", "red": "#ff0000", "white": "#ffffff", "yellow": "#ffff00",
    "aqua": "#00ffff", "cyan": "#00ffff", "lime": "#00ff00", "magenta": "#ff00ff",
    "grey": "#808080", "gray": "#808080", "pink": "#ffc0cb",
}
HEX = r"#(?:[a-f0-9]{3,4}|[a-f0-9]{6}|[a-f0-9]{8})"
COLOR = re.compile(
    rf'<(?:/color\s*|(?P<short>{HEX})|color\s*=\s*(?P<q>["\']?)'
    rf'(?P<value>{HEX}|{"|".join(COLOR_NAMES)})(?P=q)\s*)>', re.I | re.ASCII,
)
GAME_TAG = re.compile(rf"{COLOR.pattern}|{SPRITE.pattern}", COLOR.flags)
PLAYER_LIST = re.compile(r"[\w.-]{1,32}(?:,\s*[\w.-]{1,32})+")


def color_tags(text):
    return [tag[0] for tag in COLOR.finditer(text)] if "<" in text else []


def display_text(text):
    """Keep normal messages as strings. Only send styled runs for the panel to paint."""
    if not text or "<" not in text:
        return text
    runs = []
    stack = [None]
    start = 0
    for tag in COLOR.finditer(text):
        value = tag["short"] or tag["value"]
        if not value and len(stack) == 1:
            continue
        if tag.start() > start:
            runs.append((stack[-1], text[start:tag.start()]))
        if value:
            stack.append(COLOR_NAMES.get(value.lower(), value))
        else:
            stack.pop()
        start = tag.end()
    if not start:
        return text
    if start < len(text):
        runs.append((stack[-1], text[start:]))
    return runs or ""


ROLL = re.compile(r"rolls out\s+([0-9]+)\s+of\s+([0-9]+)[.!]?", re.IGNORECASE)
ROLL_COMMAND = re.compile(r"/roll(?:x|[0-9]+)?", re.IGNORECASE | re.ASCII)
REPLY_TONES = {
    "short": "Use brief, everyday chat language and common abbreviations only when they fit. Keep every detail.",
    "natural": "Use conversational language and natural contractions where applicable. Keep the original level of enthusiasm.",
    "casual": "Write like a relaxed conversation between friends. Use contractions and light slang where it fits, "
              "without adding jokes, pet names, insults or flirting.",
    "formal": "Use polished, courteous language and complete wording. Avoid slang and contractions.",
}
CONTRACTIONS = {
    "i am": "I'm", "i will": "I'll", "you are": "you're", "you will": "you'll",
    "we are": "we're", "we will": "we'll", "they are": "they're",
    "it is": "it's", "that is": "that's",
    "do not": "don't", "does not": "doesn't", "did not": "didn't", "cannot": "can't", "will not": "won't",
}
SHORTENING = {
    "thank you": "thx", "thanks": "thx", "please": "pls", "by the way": "btw",
    "i don't know": "idk", "i'll be right back": "brb",
}
CASUAL_WORDING = {"hello": "hey", "yes": "yeah", "okay": "ok", "i'll be right back": "be right back"}
FORMAL_WORDING = {
    **{short.casefold(): ("I" + words[1:] if words.startswith("i ") else words)
       for words, short in CONTRACTIONS.items() if not short.endswith("'s")},
    "i've": "I have",
    "i'd like": "I would like", "yeah": "yes", "yep": "yes", "nope": "no",
    "ok": "all right",
    "wanna": "want to", "gonna": "going to", "thx": "thank you", "pls": "please",
    "btw": "by the way", "idk": "I do not know", "brb": "I will be right back",
}
FINAL_ABBREVIATION = re.compile(r"(?:\b[A-Z]\.|\b(?:mr|mrs|ms|dr|jr|sr|vs|etc|st)\.|\b(?:[a-z]\.){2,})$", re.I)
LINK = r"(?:https?://|www\.)\S+|[\w.%+-]+@[\w.-]+\.[a-z]{2,}|(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?"


def replace_phrases(text, phrases):
    alternatives = "|".join(map(re.escape, phrases))
    pattern = rf"`[^`]+`|{LINK}|(?<![\w@./-])(?:{alternatives})(?![\w'’-])"

    def replacement(match):
        original = match[0]
        result = phrases.get(original.lower().replace("’", "'"), original)
        if phrases is CONTRACTIONS and result.endswith(("'m", "'re", "'s", "'ll")):
            if not re.match(r"\s+[\w'‘’]", text[match.end():]):
                return original
        if original.isupper():
            return result.upper()
        if original[0].isupper() and phrases is not SHORTENING and (
            original[:2].lower() != "i'" or not text[:match.start()].rstrip()
            or text[:match.start()].rstrip().endswith((".", "!", "?"))
        ):
            return result[0].upper() + result[1:]
        return result

    return re.sub(pattern.replace("'", "['’]"), replacement, text, flags=re.IGNORECASE)


def style_local_reply(text, tone):
    if tone == "formal":
        # "it's" can mean "it is" or "it has". Expand only the unambiguous forms.
        return replace_phrases(text, FORMAL_WORDING)
    text = replace_phrases(text, CONTRACTIONS)
    if tone == "short":
        return replace_phrases(text, SHORTENING)
    if tone == "casual":
        return replace_phrases(text, CASUAL_WORDING)
    return text


def preserve_reply_punctuation(source, text, tone):
    if tone == "formal" or source.rstrip("\"'”’» ").endswith("."):
        return text
    sentence = text.rstrip("\"'”’» ")
    if (sentence.endswith(".") and not sentence.endswith("..")
            and not FINAL_ABBREVIATION.search(sentence)
            and not re.search(rf"(?:{LINK})$", sentence, flags=re.IGNORECASE)):
        return sentence[:-1] + text[len(sentence):]
    return text


def is_roll_command(text):
    return ROLL_COMMAND.fullmatch(text) is not None


ROLL_FORMATS = {
    "fr": "obtient {} sur {}", "en": "rolls {} out of {}", "es": "saca {} de {}",
    "ru": "выбрасывает {} из {}", "it": "ottiene {} su {}", "de": "würfelt {} von {}",
}


def translated_roll(text, language="fr"):
    match = ROLL.fullmatch(text.strip())
    return ROLL_FORMATS[language].format(*match.groups()) if match else None


def with_sprites(text, translate, *, batch=False):
    """Translate only text, then insert it between the original game tags, without adding spaces."""
    parts = []
    slots = []
    depth = 0
    after_colon = False

    def append(fragment):
        phrase = fragment.strip()
        # A roll order often includes names that are dictionary words (One, Blue, …).
        roster = (depth and PLAYER_LIST.fullmatch(phrase) and
                  (after_colon or sum(name.strip()[0].isupper() for name in phrase.split(",")) >= 2))
        if (roster or not any(char.isalpha() for char in phrase)
                or re.fullmatch(r"(?:https?://|www\.)\S+|[\w.%+-]+@[\w.-]+\.[a-z]{2,}", phrase, re.I)):
            parts.append(fragment)
            return
        left = len(fragment) - len(fragment.lstrip())
        slots.append(len(parts) + 1)
        parts.extend((fragment[:left], phrase, fragment[left + len(phrase):]))

    start = 0
    for tag in GAME_TAG.finditer(text):
        fragment = text[start:tag.start()]
        append(fragment)
        parts.append(tag[0])
        after_colon = fragment.rstrip().endswith(":")
        if tag["value"] or tag["short"]:
            depth += 1
        elif tag[0].startswith("</"):
            depth = max(0, depth - 1)
        start = tag.end()
    append(text[start:])
    phrases = [parts[i] for i in slots]
    results = translate(phrases) if batch and len(slots) > 1 else [translate(p) for p in phrases]
    for slot, translated in zip(slots, results, strict=True):
        if not translated or not translated.strip():
            raise ValueError("La traduction est vide ou commence par une commande du jeu.")
        parts[slot] = translated.strip()
    return compact("".join(parts))


def outgoing(text, translate, *, batch=False):
    text = compact(text)
    if not text:
        raise ValueError("Écris un message ou ajoute un émoji.")
    emote = text.casefold().startswith("/me ")
    if emote:
        text = text[4:]
    elif text.startswith("/"):
        raise ValueError("Commandes prises en charge : /me et /roll.")
    result = with_sprites(text, translate, batch=batch)
    visible = COLOR.sub("", result).strip()
    if not visible or visible.startswith("/"):
        raise ValueError("La traduction est vide ou commence par une commande du jeu.")
    return "/me " + result if emote else result
