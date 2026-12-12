import re

from moteur import compact


SPRITE = re.compile(r'<sprite name="[A-Za-z0-9_-]{1,120}">')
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


def with_sprites(text, translate):
    def translate_part(phrase):
        if not any(char.isalpha() for char in phrase) or re.fullmatch(
                r"(?:https?://|www\.)\S+|[\w.%+-]+@[\w.-]+\.[a-z]{2,}", phrase, re.IGNORECASE):
            return phrase
        translated = translate(phrase)
        if not translated or not translated.strip():
            raise ValueError("La traduction est vide ou commence par une commande du jeu.")
        return translated

    translated = []
    start = 0
    for sprite in SPRITE.finditer(text):
        if phrase := text[start:sprite.start()].strip():
            translated.append(translate_part(phrase))
        translated.append(sprite[0])
        start = sprite.end()
    if phrase := text[start:].strip():
        translated.append(translate_part(phrase))
    return compact(" ".join(translated))


def outgoing(text, translate):
    text = compact(text)
    if not text:
        raise ValueError("Écris un message ou ajoute un émoji.")
    emote = text.casefold().startswith("/me ")
    if emote:
        text = text[4:]
    elif text.startswith("/"):
        raise ValueError("Commandes prises en charge : /me et /roll.")
    result = with_sprites(text, translate)
    if not result or result.startswith("/"):
        raise ValueError("La traduction est vide ou commence par une commande du jeu.")
    return "/me " + result if emote else result
