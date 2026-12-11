import re

from moteur import compact


SPRITE = re.compile(r'<sprite name="[A-Za-z0-9_-]{1,120}">')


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
        raise ValueError("Seule la commande /me est prise en charge.")
    result = with_sprites(text, translate)
    if not result or result.startswith("/"):
        raise ValueError("La traduction est vide ou commence par une commande du jeu.")
    return "/me " + result if emote else result
