import windows as win


class Reply:
    def __init__(self, source, hwnd, conversation, transport=win):
        self.source = source
        self.hwnd = hwnd
        self.key = conversation.key
        self.local = conversation.local
        self.transport = transport
        self.pointer = win.ChatPointer(hwnd, transport)
        self.target_tab = None
        self.direction = None
        self.quote_key = None
        self.quote_row = None
        self.quote_clicked = False

    def frame(self):
        if self.transport.foreground() != self.hwnd:
            raise RuntimeError("3DXChat a perdu le premier plan.")
        return self.transport.client(self.hwnd)

    def check(self, include_messages=False):
        current = self.source.conversation(self.frame(), include_messages=include_messages, allow_local=self.local)
        if not current or current.key != self.key or not current.input_rect:
            raise RuntimeError("Le canal actif a changé ou n’est plus visible.")
        return current

    def select(self):
        frame = self.frame()
        current = self.source.conversation(frame, include_messages=False, allow_local=self.local)
        if current and current.key == self.key:
            return False
        rect = self.source.chat_tab_rect(self.key, frame)
        if not rect or not frame or not frame.contains(rect.center):
            raise RuntimeError("L’onglet du canal est introuvable dans 3DXChat.")
        point = rect.center if self.local else (rect.x + min(22, rect.size[0] // 2), rect.center[1])
        self.pointer.move(point, click=True)
        return True

    def selected(self):
        current = self.source.conversation(self.frame(), include_messages=False, allow_local=self.local)
        return bool(current and current.key == self.key and current.input_rect)

    def select_quote(self):
        current = self.check()
        frame = self.frame()
        selected = self.source.selected_quote(current, frame)
        if selected == self.quote_key:
            return True
        if self.quote_clicked:
            return False
        if selected is not None:
            raise RuntimeError("Une autre citation est déjà active dans 3DXChat.")
        if self.source.input_text(current) != "":
            raise RuntimeError("Le champ de 3DXChat doit être vide. Ton brouillon est conservé ici.")
        if self.quote_row is None:
            target = self.source.quote_target(current, self.quote_key, frame)
            if target is None:
                raise RuntimeError("Affiche le message d’origine dans le chat de 3DXChat pour le citer.")
            self.quote_row, point = target
            self.pointer.move(point)
            return False
        button = self.source.quote_button(self.quote_row, self.quote_key, frame, current)
        if button:
            self.pointer.move(button, click=True)
            self.quote_clicked = True
        return False

    def check_quote(self, current):
        selected = self.source.selected_quote(current, self.frame())
        if selected != self.quote_key:
            if self.quote_key:
                raise RuntimeError("La citation n’est plus sélectionnée dans 3DXChat.")
            raise RuntimeError("Une citation est active dans le chat de 3DXChat. Ferme-la avant d’envoyer.")

    def empty_field(self):
        current = self.check()
        self.check_quote(current)
        if self.source.input_text(current) != "":
            raise RuntimeError("Le champ de 3DXChat doit être vide. Ton brouillon est conservé ici.")
        return current

    def focus(self, *, fallback=False):
        current = self.empty_field()
        if self.source.input_focused(current):
            return True
        # Enter focuses a visible, empty native chat. Never use it to pick
        # the conversation or when a quote is being composed.
        if not self.quote_key and not fallback:
            self.transport.enter(self.hwnd)
            return False
        point = (current.input_rect.x + 18, current.input_rect.y + min(12, current.input_rect.size[1] // 2))
        frame = self.transport.client(self.hwnd)
        if not frame or not frame.contains(point) or not current.input_rect.contains(point):
            raise RuntimeError("Le champ de chat se trouve hors de la fenêtre.")
        self.pointer.move(point, click=True)
        return False

    def focused(self):
        return self.source.input_focused(self.empty_field())

    def filled(self, text):
        current = self.check()
        self.check_quote(current)
        value = self.source.input_text(current)
        if value is not None and not text.startswith(value):
            raise RuntimeError("Le texte dans 3DXChat a changé. Vérifie le champ dans le jeu.")
        return value == text and self.source.input_focused(current)

    def fill(self, text):
        current = self.check()
        self.check_quote(current)
        if self.source.input_text(current) != "" or not self.source.input_focused(current):
            raise RuntimeError("Le champ de chat n’a pas pris le focus, ou il contient déjà un brouillon.")
        self.transport.type_text(self.hwnd, text)

    def submit(self, text):
        current = self.check()
        self.check_quote(current)
        if not self.source.input_focused(current) or self.source.input_text(current) != text:
            raise RuntimeError("Le texte dans 3DXChat a changé. Vérifie le champ dans le jeu.")
        self.transport.enter(self.hwnd)

    def consumed(self, text):
        current = self.check()
        value = self.source.input_text(current)
        if value is None or value == text:
            return False
        if value:
            raise RuntimeError("Le contenu du champ de 3DXChat a changé. Vérifie ton envoi.")
        return True
