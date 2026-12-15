import asyncio
import re
import unicodedata
from pathlib import Path

MODELS = Path(__file__).with_name("modeles")
MESSAGE_START = re.compile(r"^\s*\[?\d{1,2}\s*:\s*\d{2}(?:\s*:\s*\d{2})?\]?\s*")
SPEAKER = re.compile(r"^\s*[\w.\-]{1,28}\s*:\s+")
SENTENCES = re.compile(r"(?<=[.!?…])\s+(?=[^\W\d_])")
CHAT_WORDS = {
    "en-fr": {"brb": "be right back", "btw": "by the way", "idk": "I don't know",
              "nvm": "never mind", "thx": "thanks", "ty": "thank you", "pls": "please"},
    "fr-en": {"slt": "salut", "jsp": "je ne sais pas", "tkt": "t'inquiète",
              "stp": "s'il te plaît", "svp": "s'il vous plaît", "bcp": "beaucoup"},
}
SHORTCUTS = {
    "en-fr": {"hey": "Salut", "hi": "Salut", "hello": "Salut", "lol": "Mdr", "np": "Pas de souci",
              "roll order:": "Ordre de lancer :", "order to roll:": "Ordre de lancer :",
              "turn order:": "Ordre de passage :"},
    "fr-en": {"coucou": "Hey", "salut": "Hi", "mdr": "Lol", "pas de souci": "No problem"},
}


def compact(text):
    return " ".join(text.split())


def clean(text):
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(str.maketrans("’‘“”–—", "''\"\"--"))
    return "".join(char for char in text.casefold() if char.isalnum())


def message_at(lines, mouse_y):
    if not lines:
        return ""
    index = min(range(len(lines)), key=lambda i: abs(lines[i][0] - mouse_y))
    y, height, text = lines[index]
    if abs(y - mouse_y) > max(9, height * 0.8):
        return ""
    if not any(MESSAGE_START.match(line[2]) for line in lines):
        return SPEAKER.sub("", text)
    first = index
    while first > 0 and not MESSAGE_START.match(lines[first][2]):
        if lines[first][0] - lines[first - 1][0] > height * 2.25:
            break
        first -= 1
    last = index + 1
    while last < len(lines) and not MESSAGE_START.match(lines[last][2]):
        if lines[last][0] - lines[last - 1][0] > height * 2.25:
            break
        last += 1
    head = SPEAKER.sub("", MESSAGE_START.sub("", lines[first][2]))
    return compact(" ".join([head, *(line[2] for line in lines[first + 1:last])]))


class Reading:
    def __init__(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        english = Language("en-US")
        installed = list(OcrEngine.available_recognizer_languages)
        if OcrEngine.is_language_supported(english):
            self.language = english.language_tag
        elif installed:
            self.language = installed[0].language_tag
        else:
            raise RuntimeError("Installe la reconnaissance de texte anglais ou français dans Windows.")
        self.max_size = OcrEngine.max_image_dimension

    def lines(self, picture):
        import winocr
        from PIL import Image, ImageOps

        scale = min(3, self.max_size / max(picture.size))
        picture = ImageOps.autocontrast(picture.convert("L"), cutoff=1)
        picture = picture.resize(
            (int(picture.width * scale), int(picture.height * scale)), Image.Resampling.LANCZOS
        )
        async def recognize():
            return await winocr.recognize_pil(picture.convert("RGB"), self.language)

        result = asyncio.run(recognize())
        words = []
        for line in result.lines:
            for word in line.words:
                box = word.bounding_rect
                words.append(((box.y + box.height / 2) / scale,
                              box.height / scale, box.x, word.text))
        rows = []
        for word in sorted(words):
            if not rows or abs(rows[-1][0][0] - word[0]) > max(3, word[1] * 0.55):
                rows.append([])
            rows[-1].append(word)
        lines = []
        for row in rows:
            y = sum(word[0] for word in row) / len(row)
            height = max(word[1] for word in row)
            text = " ".join(word[3] for word in sorted(row, key=lambda word: word[2]))
            lines.append((y, height, text))
        return lines

    def text(self, picture):
        return " ".join(line[2] for line in self.lines(picture))


class Translator:
    def __init__(self):
        self.engines = {}

    def translate(self, text, direction):
        source, target = direction.split("-")
        if source == target:
            return text
        if source != "en" and target != "en":
            intermediate = self.translate(text, f"{source}-en")
            return self.translate(intermediate, f"en-{target}")

        import ctranslate2
        import sentencepiece

        if direction not in self.engines:
            folder = MODELS / direction
            if not (folder / "sentencepiece.model").is_file() or not (folder / "model" / "model.bin").is_file():
                raise ValueError("Les modèles de cette langue sont manquants. Réinstalle 3dxtrad.")
            tokenizer = sentencepiece.SentencePieceProcessor(
                model_proto=(folder / "sentencepiece.model").read_bytes()
            )
            engine = ctranslate2.Translator(
                str(folder / "model"), device="cpu", intra_threads=2, inter_threads=1
            )
            self.engines[direction] = tokenizer, engine
        tokenizer, engine = self.engines[direction]
        marker = "/me " if text.casefold().startswith("/me ") else ""
        sentences = SENTENCES.split(text[len(marker):])
        output = [None] * len(sentences)
        pending = []
        aliases = CHAT_WORDS.get(direction, {})
        shortcuts = SHORTCUTS.get(direction, {})
        for index, sentence in enumerate(sentences):
            entry = sentence.casefold().rstrip(" !?.…")
            if entry in shortcuts:
                trailer = sentence[len(entry):]
                output[index] = shortcuts[entry] + trailer
                continue
            sentence = re.sub(r"(?<![@/])\b\w+\b",
                              lambda match: aliases.get(match[0].casefold(), match[0]), sentence)
            tokens = tokenizer.encode(sentence, out_type=str)
            if tokens:
                pending.append((index, tokens))
        if sum(len(tokens) for _, tokens in pending) > 160:
            raise ValueError("Le message est trop long. Envoie-le en deux parties.")
        if pending:
            results = engine.translate_batch([tokens for _, tokens in pending], beam_size=4,
                                             max_input_length=160, replace_unknowns=True)
            for (index, _), result in zip(pending, results):
                output[index] = tokenizer.decode(result.hypotheses[0]).replace("▁", " ")
        return marker + compact(" ".join(part for part in output if part))
