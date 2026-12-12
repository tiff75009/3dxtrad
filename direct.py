import queue
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import ttk

import windows as win
from memoire_jeu import GameMemory
from moteur import Translator, compact
from reponse import Reply


class App:
    def __init__(self, root):
        self.root = root
        root.title("Traducteur 3DXChat · MP en direct")
        root.geometry("520x570")
        root.minsize(410, 410)
        root.attributes("-topmost", True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.events = queue.Queue()
        self.cancelled = threading.Event()
        self.source = None
        self.hwnd = None
        self.hotkey_thread = None
        self.connecting = False
        self.snapshot = None
        self.displayed = ()
        self.displayed_key = None
        self.busy = False
        self.draft_key = None
        self.hover = None
        self.still = (None, time.monotonic())
        self.next_refresh = 0
        self.next_window_check = 0
        self.engine = Translator()
        self.title = tk.StringVar(value="Messages privés")
        self.status = tk.StringVar(value="Ouvre un MP dans 3DXChat.")
        self.result = tk.StringVar()
        self.draft = tk.StringVar()
        self.create_panel()
        self.create_overlay()
        threading.Thread(target=win.hotkeys, args=(self.events, ((2, ord("R")),)), daemon=True).start()
        self.tick()

    def create_panel(self):
        panel = ttk.Frame(self.root, padding=16)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, textvariable=self.title, font=("Segoe UI", 17, "bold")).pack(anchor="w")
        ttk.Label(panel, textvariable=self.status, wraplength=460).pack(anchor="w", pady=(5, 12))
        listing = ttk.Frame(panel)
        listing.pack(fill="both", expand=True)
        self.messages = tk.Listbox(listing, exportselection=False, activestyle="none", height=12,
                                   font=("Segoe UI", 10), borderwidth=1)
        self.messages.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.messages.yview)
        scroll.pack(side="right", fill="y")
        self.messages["yscrollcommand"] = scroll.set
        self.messages.bind("<Double-Button-1>", lambda _: self.translate_selected())
        self.messages.bind("<Return>", lambda _: self.translate_selected())
        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(7, 0))
        ttk.Button(actions, text="Traduire le message", command=self.translate_selected).pack(side="left")
        ttk.Button(actions, text="Retour au jeu", command=self.to_game).pack(side="right")
        ttk.Label(panel, textvariable=self.result, wraplength=455, foreground="#175448",
                  padding=(0, 10)).pack(fill="x", anchor="w")
        ttk.Label(panel, text="Ta réponse en français").pack(anchor="w", pady=(4, 3))
        self.entry = ttk.Entry(panel, textvariable=self.draft, font=("Segoe UI", 11))
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", lambda _: self.request_reply(True))
        self.draft.trace_add("write", self.draft_changed)
        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(8, 0))
        self.send = ttk.Button(actions, text="Traduire et envoyer  ↵", command=lambda: self.request_reply(True))
        self.send.pack(side="left")
        self.preview = ttk.Button(actions, text="Aperçu anglais", command=lambda: self.request_reply(False))
        self.preview.pack(side="left", padx=8)
        ttk.Label(panel, text="Ctrl+Alt+R dans le jeu pour répondre").pack(anchor="w", pady=(8, 0))
        self.root.bind("<Escape>", lambda _: self.to_game())

    def create_overlay(self):
        self.bubble = tk.Toplevel(self.root)
        self.bubble.overrideredirect(True)
        self.bubble.attributes("-topmost", True)
        self.bubble.geometry("82x26")
        tk.Button(self.bubble, text="Traduire", command=self.translate_hover, font=("Segoe UI", 9),
                  bg="#174b43", fg="white", activebackground="#22695f", activeforeground="white",
                  borderwidth=0, cursor="hand2").pack(fill="both", expand=True)
        self.bubble.update_idletasks()
        self.bubble_hwnd = int(self.bubble.wm_frame(), 16)
        win.place_overlay(self.bubble_hwnd, win.Rect(0, 0, 82, 26))
        win.show_window(self.bubble_hwnd, 0)

    def draft_changed(self, *_):
        if not self.draft.get():
            self.draft_key = None
        elif self.draft_key is None and self.snapshot:
            self.draft_key = self.snapshot.key
        self.update_buttons()

    def update_buttons(self):
        if not hasattr(self, "send"):
            return
        target_ok = self.snapshot is not None and self.draft_key in (self.snapshot.key, None)
        self.send["state"] = "normal" if target_ok and not self.busy else "disabled"
        self.preview["state"] = "disabled" if self.busy else "normal"
        self.entry["state"] = "disabled" if self.busy else "normal"

    def run(self, action, callback):
        future = self.executor.submit(action)
        future.add_done_callback(lambda future: self.events.put(("done", (future, callback))))

    def connect(self, hwnd):
        game = GameMemory(hwnd)
        try:
            if game.locate(self.cancelled):
                return game
        except Exception:
            game.close()
            raise
        game.close()
        return None

    def refresh_connection(self):
        if self.connecting or self.busy:
            return
        hwnd = win.game_window()
        if self.hwnd == hwnd:
            return
        if self.source:
            self.source.close()
            self.source = None
            self.set_snapshot(None)
        self.hwnd = hwnd
        if hwnd:
            self.connecting = True
            self.status.set("Connexion à 3DXChat en cours…")
            self.run(lambda: self.connect(hwnd), self.on_connection)
        else:
            self.status.set("Ouvre 3DXChat et sélectionne un MP.")

    def on_connection(self, source):
        self.connecting = False
        self.source = source
        self.status.set("Ouvre un MP. Les messages s’afficheront ici.")

    def tick(self):
        try:
            while True:
                action, data = self.events.get_nowait()
                if action == "hotkeys":
                    self.hotkey_thread, registered = data
                    if not registered:
                        self.status.set("Ctrl+Alt+R est déjà pris. Le panneau reste utilisable.")
                elif action == "hotkey" and win.foreground() == self.hwnd:
                    self.open_panel()
                elif action == "done":
                    future, callback = data
                    try:
                        callback(future.result())
                    except (RuntimeError, ValueError, OSError) as exc:
                        self.connecting = False
                        self.report(str(exc))
        except queue.Empty:
            pass
        now = time.monotonic()
        if now >= self.next_window_check:
            self.refresh_connection()
            self.next_window_check = now + 1
        if self.source and now >= self.next_refresh:
            self.refresh_chat()
            self.next_refresh = now + 0.30
        self.poll_hover()
        self.timer = self.root.after(70, self.tick)

    def refresh_chat(self):
        if self.source is None:
            return
        try:
            snapshot = self.source.conversation(win.client(self.hwnd))
        except (RuntimeError, OSError, ValueError):
            snapshot = None
        self.set_snapshot(snapshot)

    def set_snapshot(self, snapshot):
        old_key = self.snapshot.key if self.snapshot else None
        key = snapshot.key if snapshot else None
        self.snapshot = snapshot
        if key != old_key:
            self.hide_hover()
            if not self.busy:
                self.result.set("")
                self.status.set("Survole un message dans le jeu ou sélectionne-le ici." if snapshot else
                                "Ouvre un MP. Les messages s’afficheront ici.")
        self.title.set(f"MP avec {snapshot.name}" if snapshot else "Messages privés")
        messages = snapshot.messages if snapshot else ()
        keys = tuple(item.key for item in messages)
        if keys != self.displayed or key != self.displayed_key:
            selection = self.messages.curselection()
            selected = self.displayed[selection[0]] if selection and selection[0] < len(self.displayed) else None
            at_end = self.messages.yview()[1] >= 0.97
            self.messages.delete(0, "end")
            for item in messages:
                self.messages.insert("end", f"{item.time}  {item.author}  ·  {compact(item.text)}".strip())
            self.displayed = keys
            self.displayed_key = key
            if selected in keys:
                self.messages.selection_set(keys.index(selected))
            if at_end or key != old_key:
                self.messages.yview_moveto(1)
        if snapshot and self.draft_key not in (key, None) and not self.busy:
            self.status.set("Le brouillon appartient à un autre MP. Rouvre-le ou efface le brouillon.")
        self.update_buttons()

    def open_panel(self):
        self.hide_hover()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.entry.focus_set()

    def to_game(self):
        if self.busy or not self.hwnd:
            return
        win.set_foreground(self.hwnd)
        self.root.iconify()

    def poll_hover(self):
        snap = self.snapshot
        if self.busy or not snap or not snap.viewport or win.foreground() != self.hwnd:
            self.hide_hover()
            return
        point = win.pointer()
        if self.hover:
            _, _, bridge = self.hover
            if bridge.contains(point):
                return
            self.hide_hover()
        if not snap.viewport.contains(point) or win.at(point) != self.hwnd:
            self.still = (None, time.monotonic())
            return
        previous, since = self.still
        if previous is None or abs(previous[0] - point[0]) > 3 or abs(previous[1] - point[1]) > 3:
            self.still = (point, time.monotonic())
            return
        if time.monotonic() - since < 0.30:
            return
        for item in reversed(snap.messages):
            if item.rectangle and item.rectangle.contains(point):
                x, y = point
                left = min(x + 10, snap.viewport.right - 82)
                area = win.Rect(left, y - 12, left + 82, y + 14)
                bridge = win.Rect(min(x - 3, area.x), area.y, max(x + 4, area.right), area.bottom)
                self.hover = (snap.key, item, bridge)
                win.show_overlay(self.bubble_hwnd, area)
                break

    def hide_hover(self):
        if self.hover:
            self.hover = None
            win.show_window(self.bubble_hwnd, 0)
            self.still = (None, time.monotonic())

    def translate_hover(self):
        hit = self.hover
        self.refresh_chat()
        if hit and self.snapshot and self.snapshot.key == hit[0]:
            item = next((msg for msg in self.snapshot.messages if msg.key == hit[1].key), None)
            if item:
                self.translate(item)

    def translate_selected(self):
        selection = self.messages.curselection()
        if self.snapshot and selection and selection[0] < len(self.snapshot.messages):
            self.translate(self.snapshot.messages[selection[0]])

    def translate(self, item):
        if self.busy:
            return
        key = self.snapshot.key
        self.open_panel()
        self.status.set("Traduction en français…")
        self.busy = True
        self.update_buttons()

        def display(text):
            self.busy = False
            if self.snapshot and self.snapshot.key == key:
                self.result.set(f"{text}\n{item.author}  ·  {item.text}")
                self.status.set("Traduction française.")
            else:
                self.status.set("Le MP actif a changé.")
            self.update_buttons()
        self.run(lambda: self.engine.translate(compact(item.text), "en-fr"), display)

    def report(self, text):
        self.busy = False
        self.status.set(text)
        self.update_buttons()

    def request_reply(self, send):
        text = compact(self.draft.get())
        if self.busy or not text:
            return "break"
        if text.startswith("/") and not text.casefold().startswith("/me "):
            self.report("Les commandes du jeu ne sont pas traduites.")
            return "break"
        if send:
            self.refresh_chat()
            if not self.snapshot or self.draft_key != self.snapshot.key:
                self.report("Le MP du brouillon doit être ouvert avant l’envoi.")
                return "break"
        reply = Reply(self.source, self.hwnd, self.snapshot) if send else None
        self.busy = True
        self.update_buttons()
        self.status.set("Traduction en anglais…")
        self.run(lambda: self.engine.translate(text, "fr-en"), lambda english: self.prepare_send(reply, english))
        return "break"

    def prepare_send(self, reply, english):
        if not english or (english.startswith("/") and not english.startswith("/me ")):
            self.report("La traduction est vide ou commence par une commande du jeu.")
            return
        self.result.set(english)
        if not reply:
            self.report("Aperçu anglais.")
            return
        if win.foreground() not in (int(self.root.wm_frame(), 16), reply.hwnd):
            self.report("Le panneau n’a plus le premier plan. Relance l’envoi depuis le traducteur.")
            return
        win.set_foreground(reply.hwnd)
        self.root.iconify()
        self.root.after(150, lambda: self.deliver(reply, english, 0))

    def deliver(self, reply, english, step):
        try:
            if step == 0:
                reply.focus()
            elif step == 1:
                reply.fill(english)
            else:
                reply.submit(english)
        except RuntimeError as exc:
            reply.pointer.restore()
            self.open_panel()
            self.report(str(exc))
            return
        if step < 2:
            self.root.after(150, lambda: self.deliver(reply, english, step + 1))
        else:
            reply.pointer.restore()
            self.draft.set("")
            self.report("Réponse anglaise soumise au chat.")

    def close(self):
        self.root.after_cancel(self.timer)
        self.cancelled.set()
        if self.hotkey_thread is not None:
            win.post_message(self.hotkey_thread, 0x0012, 0, 0)
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.source:
            self.source.close()
        self.root.destroy()


if __name__ == "__main__":
    win.enable_dpi()
    root = tk.Tk()
    app = App(root)
    root.mainloop()
