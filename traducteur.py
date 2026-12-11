import hashlib
import json
import queue
import threading
import time
import tkinter as tk
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk

import windows as win
from moteur import Reading, Translator, clean, compact, message_at


SETTINGS = Path(__file__).with_name("calibrage.json")
CALIBRATION = (
    "1/3  Encadre le nom du destinataire dans l’en-tête du MP actif.",
    "2/3  Encadre la zone des messages, sans les onglets ni le champ de saisie.",
    "3/3  Encadre le champ de saisie vide, avec « Écrire un message… » et sans l’icône d’envoi.",
)


def digest(text):
    text = compact(unicodedata.normalize("NFKC", text)).casefold()
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Chat:
    size: tuple
    title: win.Rect
    messages: win.Rect
    input: win.Rect
    title_hash: str
    empty_hash: str

    @classmethod
    def load(cls):
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
            return cls(tuple(data["size"]), win.Rect(*data["title"]), win.Rect(*data["messages"]),
                       win.Rect(*data["input"]), data["title_hash"], data["empty_hash"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self):
        tmp = SETTINGS.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.__dict__, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS)


class Calibrator:
    def __init__(self, app, hwnd, frame, picture):
        self.app, self.hwnd, self.frame, self.picture = app, hwnd, frame, picture
        self.boxes = []
        self.drag = None
        self.view = tk.Toplevel(app.root)
        self.view.title("Calibrer les messages privés")
        self.view.attributes("-topmost", True)
        self.hint = ttk.Label(self.view, text=CALIBRATION[0], padding=(12, 8))
        self.hint.pack(fill="x")
        max_width = min(frame.size[0], self.view.winfo_screenwidth() - 70)
        max_height = min(frame.size[1], self.view.winfo_screenheight() - 155)
        self.scale = min(max_width / picture.width, max_height / picture.height)
        width, height = (int(value * self.scale) for value in picture.size)
        self.canvas = tk.Canvas(self.view, width=width, height=height, cursor="crosshair",
                                highlightthickness=0)
        self.canvas.pack()
        self.preview = ImageTk.PhotoImage(picture.resize((width, height), Image.Resampling.LANCZOS))
        self.canvas.create_image(0, 0, image=self.preview, anchor="nw")
        controls = ttk.Frame(self.view, padding=8)
        controls.pack(fill="x")
        ttk.Button(controls, text="Recommencer", command=self.reset).pack(side="left")
        ttk.Button(controls, text="Annuler", command=self.close).pack(side="right")
        self.canvas.bind("<ButtonPress-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.finish)
        self.view.bind("<Escape>", lambda _: self.close())
        self.view.protocol("WM_DELETE_WINDOW", self.close)
        self.view.after_idle(self.view.focus_force)

    def reset(self):
        self.boxes.clear()
        self.canvas.delete("selection")
        self.hint["text"] = CALIBRATION[0]

    def point(self, event):
        return (max(0, min(event.x, int(self.canvas["width"]) - 1)),
                max(0, min(event.y, int(self.canvas["height"]) - 1)))

    def begin(self, event):
        self.drag = self.point(event)
        self.canvas.delete("drag")
        self.canvas.create_rectangle(*self.drag, *self.drag, outline="#4ee5bb", width=2, tags="drag")

    def move(self, event):
        if self.drag is not None:
            self.canvas.coords("drag", *self.drag, *self.point(event))

    def finish(self, event):
        if self.drag is None or len(self.boxes) >= 3:
            return
        x1, y1 = self.drag
        x2, y2 = self.point(event)
        self.drag = None
        self.canvas.delete("drag")
        rect = win.Rect(*(round(value / self.scale) for value in
                          (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))))
        min_width, min_height = ((20, 10), (110, 30), (130, 14))[len(self.boxes)]
        if rect.size[0] < min_width or rect.size[1] < min_height:
            self.hint["text"] = "La sélection est trop petite. " + CALIBRATION[len(self.boxes)]
            return
        self.canvas.create_rectangle(x1, y1, x2, y2, outline="#4ee5bb", width=2, tags="selection")
        self.boxes.append(rect)
        if len(self.boxes) < 3:
            self.hint["text"] = CALIBRATION[len(self.boxes)]
            return
        title, messages, composer = self.boxes
        try:
            if any(not (a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y)
                   for a, b in ((title, messages), (messages, composer), (title, composer))):
                raise ValueError("Les trois zones doivent être distinctes.")
            label = self.app.reader.text(self.picture.crop(title))
            placeholder = self.app.reader.text(self.picture.crop(composer))
            if len(clean(label)) < 2 or clean(label) in {
                "local", "world", "general", "général", "groupe", "group", "chat", "privé",
                "messages", "private", "privatechat", "messageprivé",
            }:
                raise ValueError("Encadre uniquement le nom affiché du destinataire du MP actif.")
            if not any(term in clean(placeholder) for term in
                       ("écrireunmessage", "ecrireunmessage", "writeamessage", "typeamessage")):
                raise ValueError("Le texte du champ vide est illisible. Encadre « Écrire un message… ».")
            chat = Chat(self.frame.size, title, messages, composer, digest(label), digest(placeholder))
            chat.save()
        except (RuntimeError, ValueError, OSError) as exc:
            self.reset()
            self.hint["text"] = str(exc) + " Reprends à l’étape 1."
            return
        self.app.chat = chat
        self.app.status.set(f"Conversation privée calibrée  ·  {label}")
        self.close()

    def close(self):
        self.app.calibrator = None
        self.picture = None
        self.view.destroy()


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Traducteur 3DXChat")
        self.root.geometry("510x380")
        self.root.minsize(470, 340)
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.chat = Chat.load()
        self.calibrator = None
        self.last_game = None
        self.hover = None
        self.still = (None, time.monotonic())
        self.hover_window = None
        self.busy = False
        self.hotkey_thread = None
        self.game_identity = (None, None)
        self.events = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.translator = Translator()
        self.reader = Reading()
        self.status = tk.StringVar(value="Passe dans un MP, puis Calibrer ou Ctrl+Alt+C."
                                   if self.chat is None else "Survole un message dans le MP calibré.")
        self.result = tk.StringVar()
        self.draft = tk.StringVar()
        self.create_panel()
        self.create_hover()
        threading.Thread(target=win.hotkeys, args=(self.events,), daemon=True).start()
        self.tick()

    def create_panel(self):
        body = ttk.Frame(self.root, padding=20)
        body.pack(expand=True, fill="both")
        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="Messages privés", font=("Segoe UI", 18, "bold")).pack(side="left")
        ttk.Button(top, text="Calibrer", command=self.calibrate_button).pack(side="right")
        ttk.Label(body, textvariable=self.status, wraplength=455, padding=(0, 10)).pack(fill="x")
        ttk.Label(body, textvariable=self.result, wraplength=455).pack(fill="x", expand=True)
        ttk.Label(body, text="Ta réponse en français").pack(anchor="w", pady=(8, 4))
        self.entry = ttk.Entry(body, textvariable=self.draft, font=("Segoe UI", 11))
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", self.send)
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(8, 0))
        self.send_button = ttk.Button(actions, text="Traduire et envoyer  ↵", command=self.send)
        self.send_button.pack(side="left")
        self.preview_button = ttk.Button(actions, text="Aperçu anglais", command=self.preview_reply)
        self.preview_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Retour au jeu", command=self.back_to_game).pack(side="right")
        ttk.Label(body, text="Dans le jeu  ·  Ctrl+Alt+R pour répondre  ·  Ctrl+Alt+C pour calibrer",
                  padding=(0, 10)).pack(anchor="w")
        self.root.bind("<Escape>", lambda _: self.back_to_game())

    def create_hover(self):
        self.bubble = tk.Toplevel(self.root)
        self.bubble.withdraw()
        self.bubble.overrideredirect(True)
        self.bubble.attributes("-topmost", True)
        button = tk.Button(self.bubble, text="Traduire", command=self.read_hover, font=("Segoe UI", 9),
                           bg="#174b43", fg="white", activebackground="#22695f",
                           activeforeground="white", padx=8, borderwidth=0, cursor="hand2")
        button.pack(fill="both", expand=True)
        self.bubble.geometry("76x27")
        self.bubble.update_idletasks()
        win.place_overlay(int(self.bubble.wm_frame(), 16), win.Rect(0, 0, 76, 27))
        self.bubble.deiconify()
        self.bubble.update_idletasks()
        self.bubble_hwnd = int(self.bubble.wm_frame(), 16)
        win.show_window(self.bubble_hwnd, 0)

    def is_game(self, hwnd):
        if not hwnd:
            return False
        if hwnd != self.game_identity[0]:
            identity = win.process(hwnd)
            self.game_identity = hwnd, identity
        identity = self.game_identity[1]
        return identity is not None and identity[0] == "3dxchat.exe"

    def valid_frame(self, hwnd):
        frame = win.client(hwnd) if self.is_game(hwnd) else None
        if not frame or self.chat is None or frame.size != self.chat.size:
            raise RuntimeError("Ouvre le MP et calibre le chat à cette taille.")
        for box in (self.chat.title, self.chat.messages, self.chat.input):
            bounds = win.Rect(0, 0, *frame.size)
            if not bounds.contains((box.x, box.y)) or not bounds.contains((box.right - 1, box.bottom - 1)):
                raise RuntimeError("Le calibrage est hors de la fenêtre. Recommence le calibrage.")
        return frame

    def check_conversation(self, hwnd, expected_frame=None):
        frame = self.valid_frame(hwnd)
        if expected_frame is not None and frame != expected_frame:
            raise RuntimeError("La fenêtre de jeu a bougé pendant l’opération.")
        title = win.capture(hwnd, self.chat.title.offset(frame.x, frame.y))
        if digest(self.reader.text(title)) != self.chat.title_hash:
            raise RuntimeError("Le MP calibré a changé ou son nom est masqué. Rouvre-le ou recalibre.")
        return frame

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.send_button["state"] = state
        self.preview_button["state"] = state
        self.entry["state"] = state

    def tick(self):
        try:
            while True:
                action, value = self.events.get_nowait()
                if action == "hotkeys":
                    self.hotkey_thread, enabled = value
                    if len(enabled) < 2:
                        self.status.set("Un raccourci est déjà pris. Les boutons restent disponibles.")
                elif action == "hotkey" and not self.busy and not self.calibrator:
                    hwnd = win.foreground()
                    if self.is_game(hwnd):
                        if value == 1:
                            self.calibrate(hwnd)
                        elif value == 2:
                            self.open_panel(hwnd)
                elif action == "result":
                    callback, future = value
                    try:
                        callback(future.result())
                    except Exception as exc:
                        self.failed(exc)
        except queue.Empty:
            pass
        self.poll_hover()
        self.root.after(65, self.tick)

    def poll_hover(self):
        hwnd = win.foreground()
        if self.is_game(hwnd):
            self.last_game = hwnd
        if not self.chat or not self.is_game(hwnd) or self.calibrator or self.busy:
            self.hide_hover()
            return
        frame = win.client(hwnd)
        if not frame or frame.size != self.chat.size:
            self.hide_hover()
            return
        area = self.chat.messages.offset(frame.x, frame.y)
        point = win.pointer()
        if self.hover:
            _, old_y, old_point, button = self.hover
            bridge = win.Rect(min(old_point[0] - 4, button.x), min(old_y - 8, button.y),
                              max(old_point[0] + 5, button.right), max(old_y + 9, button.bottom))
            if bridge.contains(point):
                return
            self.hide_hover()
        if not area.contains(point) or win.at(point) != hwnd:
            self.still = (None, time.monotonic())
            return
        old_point, since = self.still
        if old_point is None or any(abs(a - b) > 3 for a, b in zip(point, old_point)):
            self.still = (point, time.monotonic())
            return
        if time.monotonic() - since < 0.30:
            return
        x, y = point
        left = x + 12 if x + 88 <= frame.right else x - 88
        button = win.Rect(left, y - 13, left + 76, y + 14)
        self.hover = (hwnd, y, point, button)
        win.show_overlay(self.bubble_hwnd, button)

    def hide_hover(self):
        if self.hover:
            self.hover = None
            win.show_window(self.bubble_hwnd, 0)
            self.still = (None, time.monotonic())

    def calibrate_button(self):
        if self.busy or self.calibrator:
            return
        if not self.is_game(self.last_game):
            self.status.set("Ouvre ton MP, laisse le champ vide, puis appuie sur Ctrl+Alt+C dans le jeu.")
            return
        if win.set_foreground(self.last_game):
            self.calibrate(self.last_game)
        else:
            self.status.set("Retourne dans le MP et appuie sur Ctrl+Alt+C.")

    def calibrate(self, hwnd):
        self.hide_hover()
        self.root.iconify()
        self.set_busy(True)
        self.root.after(110, lambda: self.freeze(hwnd))

    def freeze(self, hwnd):
        try:
            frame = win.client(hwnd)
            if not frame:
                raise RuntimeError("La fenêtre de 3DXChat est introuvable.")
            picture = win.capture(hwnd, frame)
            self.calibrator = Calibrator(self, hwnd, frame, picture)
            self.last_game = hwnd
            self.set_busy(False)
        except RuntimeError as exc:
            self.failed(exc)

    def open_panel(self, hwnd=None):
        if hwnd:
            self.last_game = hwnd
        self.hide_hover()
        self.root.deiconify()
        self.root.lift()
        self.entry.focus_set()
        self.root.focus_force()
        self.entry.focus_set()

    def back_to_game(self):
        if self.busy:
            return
        if self.last_game:
            win.set_foreground(self.last_game)
        self.root.iconify()

    def read_hover(self):
        if not self.hover or self.busy:
            return
        hwnd, y, _, _ = self.hover
        self.hide_hover()
        self.set_busy(True)
        self.root.after(100, lambda: self.capture_message(hwnd, y))

    def capture_message(self, hwnd, y):
        try:
            frame = self.check_conversation(hwnd)
            area = self.chat.messages.offset(frame.x, frame.y)
            picture = win.capture(hwnd, area)
        except RuntimeError as exc:
            self.failed(exc)
            return
        self.open_panel(hwnd)
        self.status.set("Traduction du message…")
        self.result.set("")
        self.submit(lambda: self.translate_hover(picture, y - area.y), self.show_message)

    def translate_hover(self, picture, y):
        original = message_at(self.reader.lines(picture), y)
        if not original:
            raise RuntimeError("Aucun texte lisible sous le pointeur. Survole une ligne du message.")
        return original, self.translator.translate(original, "en-fr")

    def show_message(self, message):
        original, translated = message
        self.result.set(f"{translated}\n\n{original}")
        self.status.set("Message traduit en français.")
        self.set_busy(False)
        self.entry.focus_set()

    def submit(self, job, callback):
        future = self.executor.submit(job)
        future.add_done_callback(lambda future: self.events.put(("result", (callback, future))))

    def failed(self, exc):
        self.set_busy(False)
        self.open_panel()
        self.status.set(str(exc))

    def preview_reply(self):
        if not self.busy and compact(self.draft.get()):
            self.prepare_reply(False)

    def send(self, _=None):
        if not self.busy and compact(self.draft.get()):
            if not self.chat or not self.is_game(self.last_game):
                self.status.set("Calibre le MP avant d’envoyer. L’aperçu anglais reste disponible.")
            else:
                self.prepare_reply(True)
        return "break"

    def prepare_reply(self, send):
        text = compact(self.draft.get())
        self.set_busy(True)
        self.status.set("Traduction de ta réponse…")
        self.submit(lambda: self.translator.translate(text, "fr-en"),
                    lambda english: self.ready_reply(english, send))

    def ready_reply(self, english, send):
        self.result.set(english)
        if not clean(english):
            raise RuntimeError("La traduction est vide.")
        if not send:
            self.status.set("Aperçu anglais.")
            self.set_busy(False)
            return
        if english.startswith("/") and not english.startswith("/me "):
            raise RuntimeError("L’envoi des commandes du jeu est désactivé.")
        hwnd = self.last_game
        active = win.foreground()
        if active != int(self.root.wm_frame(), 16) and active != hwnd:
            raise RuntimeError("Fenêtre active différente. Relance l’envoi depuis le traducteur.")
        if not win.set_foreground(hwnd) and win.foreground() != hwnd:
            raise RuntimeError("Le premier plan n’a pas pu être rendu à 3DXChat.")
        self.root.iconify()
        self.root.after(130, lambda: self.fill_reply(hwnd, english))

    def fill_reply(self, hwnd, english):
        try:
            frame = self.check_conversation(hwnd)
            composer = self.chat.input.offset(frame.x, frame.y)
            picture = win.capture(hwnd, composer)
            if digest(self.reader.text(picture)) != self.chat.empty_hash:
                raise RuntimeError("Laisse le champ de saisie du jeu vide avant l’envoi.")
            position = win.pointer()
            win.click(hwnd, composer.center)
        except RuntimeError as exc:
            self.failed(exc)
            return
        self.root.after(110, lambda: self.type_reply(hwnd, frame, composer, english, position))

    def type_reply(self, hwnd, frame, composer, english, position):
        try:
            self.check_conversation(hwnd, frame)
            win.type_text(hwnd, english)
        except RuntimeError as exc:
            self.failed(exc)
            return
        self.root.after(200, lambda: self.confirm_text(hwnd, frame, composer, english, position))

    def confirm_text(self, hwnd, frame, composer, english, position):
        try:
            self.check_conversation(hwnd, frame)
            picture = win.capture(hwnd, composer)
            if clean(self.reader.text(picture)) != clean(english):
                raise RuntimeError("La traduction saisie dans le jeu n’a pas pu être vérifiée. "
                                   "Relis le champ de saisie avant de l’envoyer.")
            win.enter(hwnd)
        except RuntimeError as exc:
            self.failed(exc)
            return
        if win.foreground() == hwnd:
            win.set_cursor(*position)
        self.set_busy(False)
        self.draft.set("")
        self.status.set("Réponse anglaise envoyée au chat.")

    def close(self):
        if self.hotkey_thread is not None:
            win.post_message(self.hotkey_thread, 0x0012, 0, 0)
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


if __name__ == "__main__":
    win.enable_dpi()
    app = App()
    app.root.mainloop()
