import re

from moteur import compact


SPRITE = re.compile(r'<sprite name="[A-Za-z0-9_-]{1,120}">')
ROLL = re.compile(r"rolls out\s+([0-9]+)\s+of\s+([0-9]+)[.!]?", re.IGNORECASE)
ROLL_COMMAND = re.compile(r"/roll(?:x|[0-9]+)?", re.IGNORECASE | re.ASCII)


def is_roll_command(text):
    return ROLL_COMMAND.fullmatch(text) is not None


def translated_roll(text):
    match = ROLL.fullmatch(text.strip())
    return f"obtient {match[1]} sur {match[2]}" if match else None


def with_sprites(text, translate):
    translated = []
    start = 0
    for sprite in SPRITE.finditer(text):
        if phrase := text[start:sprite.start()].strip():
            translated.append(translate(phrase))
        translated.append(sprite[0])
        start = sprite.end()
    if phrase := text[start:].strip():
        translated.append(translate(phrase))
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
