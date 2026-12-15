"""Lecture seule des objets texte du client Windows 64 bits."""

import ctypes as C
import math
import re
import struct
from ctypes import wintypes as W
from dataclasses import dataclass

from windows import Rect, api, close_handle, kernel, open_process, process


class RegionInfo(C.Structure):
    _fields_ = [
        ("base", C.c_void_p), ("allocation", C.c_void_p), ("alloc_protect", W.DWORD),
        ("partition", W.WORD), ("size", C.c_size_t), ("state", W.DWORD),
        ("protect", W.DWORD), ("type", W.DWORD),
    ]


query = api(kernel, "VirtualQueryEx", C.c_size_t, W.HANDLE, C.c_void_p,
            C.POINTER(RegionInfo), C.c_size_t)
read = api(kernel, "ReadProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, C.c_void_p,
           C.c_size_t, C.POINTER(C.c_size_t))
POINTER = struct.Struct("<Q")
OBJECT_STRING = struct.Struct("<QQi")
RECT_LAYOUT = struct.Struct("<14f")
FIELDS = struct.Struct("<QQQiI")
LOCAL_CHANNEL = "room-local"
COMMAND_KINDS = {1: "emote", 2: "roll"}
CHAT_NICKNAME_START = re.compile(r'^<color=[^>]+><size=[^>]+>[^<]+</size></color>(?:<color=[^>]+>)?')
RENDERED_QUOTE = re.compile(
    r"^<color=[^>]+><size=[^>]+>([^<]+)</size></color>"
    r"<color=[^>]+>([^<]+?):</color>\s*(.+)$", re.DOTALL
)


class LayoutError(RuntimeError):
    pass


@dataclass(frozen=True)
class QuotedMessage:
    key: tuple | None
    author: str
    text: str
    time: str


@dataclass(frozen=True)
class Message:
    key: tuple
    author: str
    text: str
    time: str
    rectangle: Rect | None
    sender: str = ""
    kind: str = "chat"
    quote: QuotedMessage | None = None

    @property
    def provisional(self):
        return len(self.key) == 2  # Temporary identity from the Unity row and text addresses.

    @property
    def content(self):
        return self.text, self.kind, self.author, self.time, self.sender, self.quote


@dataclass(frozen=True)
class Conversation:
    key: tuple[int, str, int]
    name: str
    input: int
    input_rect: Rect | None
    viewport: Rect | None
    messages: tuple[Message, ...]

    @property
    def local(self):
        return self.key[1] == LOCAL_CHANNEL


class GameMemory:
    def __init__(self, window):
        identity = process(window)
        if not identity or identity[0] != "3dxchat.exe":
            raise RuntimeError("La fenêtre 3DXChat est introuvable.")
        self.pid = identity[1]
        self.handle = open_process(0x410, False, self.pid)
        if not self.handle:
            raise RuntimeError("Windows n’autorise pas la lecture du processus 3DXChat.")
        self.buffer = C.create_string_buffer(4 * 1024 * 1024)
        self.count = C.c_size_t()
        self.manager_class = 0
        self.graphics_registry = 0
        self.profile_nodes = None
        self.nickname_label = 0
        self.names = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.handle:
            close_handle(self.handle)
            self.handle = None

    def read(self, address, size):
        if not self.handle or not 0x10000 < address < 0x800000000000 or not 0 < size <= len(self.buffer):
            return b""
        if read(self.handle, address, self.buffer, size, C.byref(self.count)):
            return self.buffer[:self.count.value]
        return b""

    def regions(self):
        info = RegionInfo()
        address = 0
        while query(self.handle, address, C.byref(info), C.sizeof(info)):
            start = info.base or 0
            address = start + info.size
            if (info.state == 0x1000 and info.type == 0x20000 and
                    not info.protect & 0x100 and info.protect & 0xff in (2, 4, 8)):
                yield start, info.size

    def chunks(self, regions, overlap=0):
        step = len(self.buffer) - overlap
        for start, size in regions:
            for offset in range(0, size, step):
                data = self.read(start + offset, min(len(self.buffer), size - offset))
                if data:
                    yield start + offset, data

    def class_name(self, cls):
        if not cls:
            return ""
        if cls in self.names:
            return self.names[cls]
        data = self.read(cls, 32)
        if len(data) != 32:
            return ""
        pointer = POINTER.unpack_from(data, 16)[0]
        name = self.read(pointer, 96).partition(b"\0")[0]
        if name and name.isascii():
            result = name.decode("ascii")
            self.names[cls] = result
            return result
        return ""

    def string(self, address, cls=None, limit=4000):
        data = self.read(address, OBJECT_STRING.size)
        if len(data) != OBJECT_STRING.size:
            return None
        actual_class, _, length = OBJECT_STRING.unpack(data)
        if not 0 <= length <= limit or (cls is not None and actual_class != cls):
            return None
        if cls is None and self.class_name(actual_class) != "String":
            return None
        if length == 0:
            return ""
        data = self.read(address + OBJECT_STRING.size, length * 2)
        if len(data) != length * 2:
            return None
        return data.decode("utf-16-le", errors="replace")

    def pointer(self, address):
        data = self.read(address, 8)
        return POINTER.unpack(data)[0] if len(data) == 8 else 0

    def number(self, address, size=4):
        data = self.read(address, size)
        return int.from_bytes(data, "little") if len(data) == size else -1

    def kind(self, obj):
        return self.class_name(self.pointer(obj))

    def field_names(self, cls):
        pointer = self.pointer(cls + 0x80)
        count = self.number(cls + 0x11C, 2)
        if not 0 < count <= 420:
            return {}
        data = self.read(pointer, count * FIELDS.size)
        if len(data) != count * FIELDS.size:
            return {}
        return {
            self.read(name, 100).partition(b"\0")[0]: field
            for name, _, parent, field, _ in FIELDS.iter_unpack(data) if parent == cls
        }

    def locate(self, cancelled):
        regions = sorted(self.regions(), key=lambda entry: (entry[1] > 4_000_000, entry[0]))
        # A long session can occupy many GB. Try the first matching names
        # immediately, keeping the complete search if they were duplicates.
        if self._locate(regions, cancelled, first_only=True):
            return True
        if cancelled.is_set():
            return False
        return self._locate(regions, cancelled, first_only=False)

    def _locate(self, regions, cancelled, first_only):
        names = {b"\0NewChatManager\0": set(), b"\0GraphicRegistry\0": set()}
        for base, block in self.chunks(regions, 256):
            if cancelled.is_set():
                return False
            for marker, addresses in names.items():
                start = block.find(marker)
                while start >= 0:
                    addresses.add(base + start + 1)
                    start = block.find(marker, start + len(marker))
            if first_only and all(names.values()):
                break
        else:
            first_only = False
        checks = (
            (b"\0NewChatManager\0", "manager_class", {b"_chatContent": 0x100, b"_inputField": 0x70}),
            (b"\0GraphicRegistry\0", "graphics_registry", {b"m_Graphics": 0x10}),
        )
        remaining = {
            attr: ([POINTER.pack(address) for address in names[marker]], expected)
            for marker, attr, expected in checks if names[marker]
        }
        for base, block in self.chunks(regions, 512):
            if cancelled.is_set():
                return False
            for attr, (needles, expected) in remaining.copy().items():
                cls = self.find_class(base, block, needles, expected)
                if cls:
                    setattr(self, attr, cls)
                    del remaining[attr]
            if not remaining:
                break
        if first_only and remaining:
            return False
        if self.manager_class:
            return True
        raise LayoutError("Cette version du client ne présente pas la structure de chat reconnue.")

    def find_class(self, base, block, needles, expected):
        for needle in needles:
            offset = block.find(needle)
            while offset >= 0:
                candidate = base + offset - 16
                if (candidate % 8 == 0 and 16 <= offset <= len(block) - 112
                        and POINTER.unpack_from(block, offset + 104)[0] == candidate):
                    fields = self.field_names(candidate)
                    if all(fields.get(name) == value for name, value in expected.items()):
                        return candidate
                offset = block.find(needle, offset + 8)
        return 0

    def manager(self):
        if not self.manager_class:
            return 0
        static = self.pointer(self.manager_class + 0xB8)
        manager = self.pointer(static + 8)
        return manager if self.pointer(manager) == self.manager_class else 0

    def children(self, transform):
        count = self.number(transform + 0x80)
        if not 0 < count <= 1200:
            return ()
        data = self.read(self.pointer(transform + 0x70), count * 8)
        return tuple(address for address, in POINTER.iter_unpack(data) if address)

    def component(self, transform, expected):
        game_object = self.pointer(transform + 0x30)
        count = self.number(game_object + 0x40)
        if not 0 < count <= 40:
            return 0
        data = self.read(self.pointer(game_object + 0x30), count * 16)
        for offset in range(8, len(data), 16):
            native = POINTER.unpack_from(data, offset)[0]
            if native == transform:
                continue
            obj = self.pointer(native + 0x28)
            if self.kind(obj) == expected and self.pointer(obj + 0x10) == native:
                return obj
        return 0

    def transform_of(self, obj):
        native = self.pointer(obj + 0x10)
        game_object = self.pointer(native + 0x30)
        return self.pointer(self.pointer(game_object + 0x30) + 8)

    def private_recipient(self, pm):
        if self.kind(pm) != "PMPanel":
            return None
        partner = self.string(self.pointer(pm + 0xC8), limit=256)
        button = self.pointer(pm + 0x18)
        label = self.pointer(pm + 0x20)
        name = self.string(self.pointer(label + 0xD8)) if self.kind(label) == "TextMeshProUGUI" else None
        if partner and name and self.kind(button) == "Button":
            return partner, name, button
        return None

    def node_is_active(self, transform):
        game_object = self.pointer(transform + 0x30)
        return self.number(game_object + 0x56, 1) == 1

    def node_name(self, transform):
        game_object = self.pointer(transform + 0x30)
        return self.read(self.pointer(game_object + 0x60), 64).partition(b"\0")[0]

    def canvas_root(self, name):
        registry = self.pointer(self.pointer(self.graphics_registry + 0xB8))
        if self.kind(registry) != "GraphicRegistry":
            return 0
        graphics = self.pointer(registry + 0x10)
        entries = self.pointer(graphics + 0x18)
        count = self.number(graphics + 0x20)
        if self.kind(entries) != "Entry[]" or not 0 < count <= min(256, self.number(entries + 0x18)):
            return 0
        for index in range(count):
            canvas = self.pointer(entries + 0x28 + index * 24)
            if self.kind(canvas) != "Canvas":
                continue
            root = self.transform_of(canvas)
            if self.node_name(root) == name:
                return root
        return 0

    def named_child(self, node, name):
        return next((child for child in self.children(node) if self.node_name(child) == name), 0)

    def own_nickname(self):
        if not self.nickname_label:
            node = self.canvas_root(b"Main_Canvas")
            for name in (b"DownScale", b"TOP BUTTONS", b"Nickname Panel", b"Avatar Name", b"Nickname Text"):
                node = self.named_child(node, name)
                if not node:
                    return ""
            self.nickname_label = self.component(node, "Text")
        return self.string(self.pointer(self.nickname_label + 0xE0), limit=128) or ""

    def profile_menu_nodes(self):
        root = self.canvas_root(b"ContextAvatar_Canvas")
        for layer in self.children(root):
            for node in self.children(layer):
                menu = self.component(node, "NewContextAvatarWindow")
                if not menu:
                    continue
                # The game's layout controller positions this specific Profile button.
                button = self.transform_of(self.pointer(menu + 0x48))
                if self.node_name(button) != b"QuadButton Profile":
                    continue
                main = self.named_child(node, b"Main")
                title = self.named_child(main, b"Title")
                for child in self.children(title):
                    if label := self.component(child, "TextMeshProUGUI"):
                        return node, child, label, button
        return None

    def profile_menu(self, frame):
        if not frame:
            return None
        nodes = self.profile_nodes
        if not nodes or self.node_name(nodes[3]) != b"QuadButton Profile":
            nodes = self.profile_nodes = self.profile_menu_nodes()
        if not nodes:
            # The context menu may only be instantiated by the first right click.
            return None
        menu, title, label, button = nodes
        cache = {}
        rect = self.screen_rect(button, frame, cache)
        if not rect or not rect.contains(rect.center) or not frame.contains(rect.center):
            return None
        name = self.string(self.pointer(label + 0xD8), limit=128)
        if not name or not self.screen_rect(title, frame, cache):
            return None
        native_button = self.component(button, "Button")
        if not native_button or self.number(native_button + 0xD0, 1) != 1:
            return None
        if self.node_is_active(menu) and self.number(native_button + 0xE0, 1) == 1:
            return name.strip(), rect
        return None

    def screen_rect(self, transform, frame, cache):
        if frame is None:
            return None

        def layout(node, depth=0):
            if not node or depth > 16:
                return None
            if node in cache:
                return cache[node]
            data = self.read(node + 0xB8, RECT_LAYOUT.size)
            if not self.node_is_active(node) or len(data) != RECT_LAYOUT.size:
                return None
            rx, ry, rw, rh, ax, ay, bx, by, dx, dy, _, _, px, py = RECT_LAYOUT.unpack(data)
            if not all(math.isfinite(v) and abs(v) <= 100_000
                       for v in (rx, ry, rw, rh, ax, ay, bx, by, dx, dy, px, py)):
                return None
            parent = self.pointer(node + 0x90)
            if not parent:
                if rw <= 0 or rh <= 0:
                    return None
                value = (0, 0, rw, rh, 1, 1, rw, rh)
            else:
                ancestor = layout(parent, depth + 1)
                scales = self.read(node + 0x64, 8)
                if not ancestor or len(scales) != 8:
                    return None
                left, bottom, width, height, sx, sy, canvas_w, canvas_h = ancestor
                scale_x, scale_y = struct.unpack("<2f", scales)
                if not (0 < scale_x <= 20 and 0 < scale_y <= 20):
                    return None
                origin_x = left + width * (ax + (bx - ax) * px) + dx * sx
                origin_y = bottom + height * (ay + (by - ay) * py) + dy * sy
                sx, sy = sx * scale_x, sy * scale_y
                value = (origin_x + rx * sx, origin_y + ry * sy, rw * sx, rh * sy,
                         sx, sy, canvas_w, canvas_h)
            cache[node] = value
            return value

        result = layout(transform)
        if result is None:
            return None
        left, bottom, width, height, _, _, cw, ch = result
        sx, sy = frame.size[0] / cw, frame.size[1] / ch
        return Rect(round(frame.x + left * sx), round(frame.bottom - (bottom + height) * sy),
                    round(frame.x + (left + width) * sx), round(frame.bottom - bottom * sy))

    def conversation(self, frame=None, include_messages=True, *, allow_local=False):
        manager = self.manager()
        content = self.pointer(manager + 0x100)
        if not manager or self.kind(content) != "ChatContent":
            return None
        canvas = self.pointer(manager + 0x50)
        if self.kind(canvas) != "GameObject" or self.number(self.pointer(canvas + 0x10) + 0x56, 1) != 1:
            return None
        mode = self.number(content + 0x80)
        if mode == 1 and allow_local:
            partner, name = LOCAL_CHANNEL, "Local"
            button = self.pointer(manager + 0x38)
            if button != self.pointer(content + 0x60):
                return None
        elif mode == 4:
            exit_pm = self.pointer(manager + 0x68)
            pm = self.pointer(exit_pm + 0x40)
            recipient = self.private_recipient(pm)
            if not recipient:
                return None
            partner, name, button = recipient
        else:
            return None
        pane = self.pointer(self.pointer(content + 0x100) + 0x10)
        if not partner or not button or not name or not pane:
            return None
        parent = 0
        for child in self.children(pane):
            tab = self.component(child, "ChatTabParent")
            if tab and self.pointer(tab + 0x18) == button and self.node_is_active(child):
                parent = child
                break
        # A newly opened PM has an active recipient and input before it gets a message container.
        if not parent and (mode != 4 or self.pointer(content + 0x150)):
            return None
        input_field = self.pointer(manager + 0x70)
        if self.kind(input_field) != "TMP_InputField" or input_field != self.pointer(content + 0x30):
            return None
        cache = {}
        viewport = self.screen_rect(self.pointer(pane + 0x90), frame, cache)
        input_rect = self.screen_rect(self.transform_of(input_field), frame, cache)
        messages = self.messages_in(parent, frame, cache) if parent and include_messages else ()
        if (self.number(content + 0x80) != mode
                or (mode == 4 and (self.pointer(exit_pm + 0x40) != pm
                                   or self.private_recipient(pm) != recipient))
                or (parent and self.pointer(parent + 0x90) != pane)):
            return None
        return Conversation((self.pid, partner, button), name, input_field, input_rect,
                            viewport, messages)

    def messages_in(self, parent, frame=None, cache=None):
        messages = []
        for node, msg in self.message_nodes(parent):
            raw = self.read(msg + 0x28, 0x138)
            if len(raw) != 0x138:
                continue
            nick, body = struct.unpack_from("<QQ", raw)
            text = self.string(body)
            if not text:
                continue
            timestamp = self.string(POINTER.unpack_from(raw, 0x38)[0]) or ""
            sender = self.string(POINTER.unpack_from(raw, 0xB8)[0], limit=256) or ""
            external_id = self.string(POINTER.unpack_from(raw, 0xC8)[0])
            key = (external_id,) if external_id else (msg, body)
            rect = self.screen_rect(node, frame, cache) if frame else None
            author = self.string(nick) or ""
            # Message._commandEnum in this client identifies /me (1) and /roll (2).
            command = struct.unpack_from("<i", raw, 0x40)[0]
            kind = COMMAND_KINDS.get(command, "chat")
            reply = POINTER.unpack_from(raw, 0x130)[0]
            quote = self.quoted_message(reply) if reply else None
            # The object can be recycled or receive its message ID while we read its strings.
            if (self.read(msg + 0x28, 16) != raw[:16]
                    or self.pointer(msg + 0xF0) != POINTER.unpack_from(raw, 0xC8)[0]
                    or (reply and self.pointer(msg + 0x158) != reply)):
                continue
            messages.append(Message(key, author, text, timestamp.strip(), rect, sender, kind, quote))
        return tuple(messages)

    def quoted_message(self, reply):
        if self.kind(reply) != "Reply" or not self.node_is_active(self.transform_of(reply)):
            return None
        reference = self.pointer(reply + 0x28)
        # Reply stores the local message ID, which differs from the server ID at +0xF0.
        local_id = self.string(self.pointer(reply + 0x30), limit=256)
        if local_id and self.kind(reference) == "Message":
            raw = self.read(reference + 0x28, 0xD0)
            if len(raw) == 0xD0:
                nick, body, local = struct.unpack_from("<QQQ", raw)
                if self.string(local, limit=256) == local_id:
                    author, text = self.string(nick), self.string(body)
                    if author and text:
                        stamp = self.string(POINTER.unpack_from(raw, 0x38)[0]) or ""
                        external_id = self.string(POINTER.unpack_from(raw, 0xC8)[0])
                        key = (external_id,) if external_id else (reference, body)
                        if self.read(reference + 0x28, 24) == raw[:24]:
                            return QuotedMessage(key, author, text, stamp.strip())
        # The game still has a rendered excerpt when the original row is unavailable.
        label = self.pointer(reply + 0x18)
        if self.kind(label) == "TextMeshProUGUI":
            rendered = self.string(self.pointer(label + 0xD8))
            if parsed := RENDERED_QUOTE.fullmatch(rendered or ""):
                stamp, author, text = (part.strip() for part in parsed.groups())
                if author and text:
                    return QuotedMessage(None, author, text, stamp)
        return None

    def quote_target(self, chat, wanted, frame):
        if not chat.viewport or not frame:
            return None
        # Match the row by server ID. Its body and author do not uniquely identify it.
        content = self.pointer(self.manager() + 0x100)
        pane = self.pointer(self.pointer(content + 0x100) + 0x10)
        cache = {}
        for parent in self.children(pane):
            tab = self.component(parent, "ChatTabParent")
            if not tab or self.pointer(tab + 0x18) != chat.key[2] or not self.node_is_active(parent):
                continue
            for _, msg in self.message_nodes(parent):
                if self.string(self.pointer(msg + 0xF0)) != wanted[0]:
                    continue
                label = self.pointer(msg + 0x18)
                rect = self.screen_rect(self.transform_of(label), frame, cache)
                if not rect:
                    return None
                point = (rect.x + min(12, rect.size[0] // 2), rect.center[1])
                if chat.viewport.contains(point) and frame.contains(point):
                    return msg, point
                return None
        return None

    def quote_button(self, msg, wanted, frame, chat):
        if self.string(self.pointer(msg + 0xF0)) != wanted[0]:
            return None
        context = self.pointer(msg + 0x20)
        if self.kind(context) != "MessageContext" or self.pointer(context + 0x30) != msg:
            return None
        button = self.pointer(context + 0x28)
        if (self.kind(button) != "Button" or self.number(button + 0xD0, 1) != 1
                or self.number(button + 0xE0, 1) != 1):
            return None
        rect = self.screen_rect(self.transform_of(button), frame, {})
        if rect and rect.contains(rect.center) and frame.contains(rect.center) and chat.viewport.contains(rect.center):
            return rect.center
        return None

    def selected_quote(self, chat, frame):
        content = self.pointer(self.manager() + 0x100)
        composer = self.pointer(content + 0x128)
        if self.kind(composer) != "ReplyingTo" or self.pointer(composer + 0x28) != chat.input:
            return None
        if not self.screen_rect(self.transform_of(composer), frame, {}):
            return None
        original = self.pointer(composer + 0x30)
        if self.kind(original) == "Message" and (key := self.string(self.pointer(original + 0xF0))):
            return (key,)
        return ()  # The game shows a citation whose target has no confirmed ID yet.

    def message_nodes(self, parent):
        for node in dict.fromkeys(self.children(parent)):
            if msg := self.component(node, "Message"):
                yield node, msg

    def profile_message_point(self, chat, wanted, frame):
        if not chat.viewport or not frame:
            return None
        content = self.pointer(self.manager() + 0x100)
        pane = self.pointer(self.pointer(content + 0x100) + 0x10)
        cache = {}
        for parent in self.children(pane):
            tab = self.component(parent, "ChatTabParent")
            if not tab or self.pointer(tab + 0x18) != chat.key[2] or not self.node_is_active(parent):
                continue
            for _, msg in reversed(tuple(self.message_nodes(parent))):
                sender = self.string(self.pointer(msg + 0xE0), limit=256)
                if sender != wanted.sender or self.string(self.pointer(msg + 0x28)) != wanted.author:
                    continue
                label = self.pointer(msg + 0x18)
                if self.kind(label) != "TextMeshProUGUI":
                    continue
                transform = self.transform_of(label)
                rect = self.screen_rect(transform, frame, cache)
                if not rect or rect.bottom <= chat.viewport.y or rect.y >= chat.viewport.bottom:
                    continue
                point = self.nickname_point(label, transform, rect, wanted.author)
                if point and chat.viewport.contains(point) and frame.contains(point):
                    return point
        return None

    def nickname_point(self, label, transform, rect, author):
        text = self.string(self.pointer(label + 0xD8))
        prefix = CHAT_NICKNAME_START.match(text or "")
        if not prefix or not text.startswith(author, prefix.end()):
            return None
        start = len(prefix[0].encode("utf-16-le")) // 2
        end = start + len(author.encode("utf-16-le")) // 2
        info = self.pointer(label + 0x368)
        if self.kind(info) != "TMP_TextInfo":
            return None
        chars = self.pointer(info + 0x38)
        count = self.number(info + 0x18)
        if self.kind(chars) != "TMP_CharacterInfo[]" or not 0 < count <= self.number(chars + 0x18):
            return None
        cls = self.pointer(self.pointer(chars) + 0x40)
        size = self.number(cls + 0xF8) - 16
        if size != 376:
            return None
        layout = self.read(transform + 0xB8, 16)
        raw = self.read(chars + 0x20, min(count, 64) * size)
        if len(layout) != 16 or len(raw) != min(count, 64) * size:
            return None
        left, bottom, width, height = struct.unpack("<4f", layout)
        if not all(math.isfinite(value) for value in (left, bottom, width, height)) or min(width, height) <= 0:
            return None
        for offset in range(0, len(raw), size):
            source_index = struct.unpack_from("<i", raw, offset + 4)[0]
            if not start <= source_index < end:
                continue
            # TMP_CharacterInfo top-left and bottom-right in the label's local space.
            x1, y1 = struct.unpack_from("<2f", raw, offset + 0xF0)
            x2, y2 = struct.unpack_from("<2f", raw, offset + 0x114)
            if not (left <= x1 < x2 <= left + width and bottom <= y2 < y1 <= bottom + height):
                continue
            return (
                round(rect.x + ((x1 + x2) / 2 - left) * rect.size[0] / width),
                round(rect.bottom - ((y1 + y2) / 2 - bottom) * rect.size[1] / height),
            )
        return None

    def private_panels(self, content):
        # A PM has no ChatTabParent until its first message. The current client
        # keeps those buttons in groups on the configured side of the chat.
        root = self.transform_of(self.pointer(content + 0x140))
        layout = self.named_child(root, b"CHAT MAIN Layout")
        for side in self.children(layout):
            if self.node_name(side) not in (b"LeftPMLayout", b"RightPMLayout", b"TopPMLayout", b"BottomPMLayout"):
                continue
            for group in self.children(side):
                if not self.node_is_active(group):
                    continue
                if pm := self.component(group, "PMPanel"):
                    yield pm
                else:
                    for node in self.children(group):
                        if self.node_is_active(node) and (pm := self.component(node, "PMPanel")):
                            yield pm
        # Older layouts expose the list directly.
        users = self.pointer(self.pointer(content + 0x38) + 0x10)
        users_transform = self.pointer(self.pointer(users + 0x30) + 8)
        for node in self.children(users_transform):
            if self.node_is_active(node) and (pm := self.component(node, "PMPanel")):
                yield pm

    def conversations(self, frame, *, include_messages=True):
        active = self.conversation(frame, include_messages=include_messages, allow_local=True)
        manager = self.manager()
        local_button = self.pointer(manager + 0x38)
        tabs = self.pointer(manager + 0x1A8)
        array = self.pointer(tabs + 0x10)
        size = self.number(tabs + 0x18)
        addresses = b""
        if self.kind(array) == "ChatTabParent[]" and 0 < size <= min(256, self.number(array + 0x18)):
            addresses = self.read(array + 0x20, size * 8)
        conversations = {}
        for tab, in POINTER.iter_unpack(addresses):
            if self.kind(tab) != "ChatTabParent":
                continue
            button = self.pointer(tab + 0x18)
            if active and active.key[2] == button:
                conversations[active.key] = active
                continue
            if button and button == local_button:
                key = self.pid, LOCAL_CHANNEL, button
                messages = self.messages_in(self.transform_of(tab)) if include_messages else ()
                conversations[key] = Conversation(key, "Local", 0, None, None, messages)
                continue
            pm = self.component(self.transform_of(button), "PMPanel")
            if not pm or self.pointer(pm + 0x18) != button:
                continue
            if recipient := self.private_recipient(pm):
                partner, name, _ = recipient
                key = self.pid, partner, button
                messages = self.messages_in(self.transform_of(tab)) if include_messages else ()
                conversations[key] = Conversation(key, name, 0, None, None, messages)
        # The private-user list also holds tabs that have never had a message.
        content = self.pointer(manager + 0x100)
        known_buttons = {key[2] for key in conversations}
        for pm in self.private_panels(content):
            if self.pointer(pm + 0x18) in known_buttons:
                continue
            if recipient := self.private_recipient(pm):
                partner, name, button = recipient
                key = self.pid, partner, button
                conversations.setdefault(key, Conversation(key, name, 0, None, None, ()))
        if active:
            conversations[active.key] = active
        return active, tuple(sorted(conversations.values(), key=lambda chat: not chat.local))

    def local_available(self, chat):
        button = self.pointer(self.manager() + 0x38)
        return bool(button and chat.key[2] == button and self.node_is_active(self.transform_of(button)))

    def chat_tab_rect(self, key, frame):
        _, tabs = self.conversations(None, include_messages=False)
        if not any(tab.key == key for tab in tabs):
            return None
        manager = self.manager()
        canvas = self.pointer(manager + 0x50)
        if self.number(self.pointer(canvas + 0x10) + 0x56, 1) != 1:
            return None
        if key[1] == LOCAL_CHANNEL:
            content = self.pointer(manager + 0x100)
            if key[2] != self.pointer(manager + 0x38) or key[2] != self.pointer(content + 0x60):
                return None
        return self.screen_rect(self.transform_of(key[2]), frame, {})

    def emojis(self):
        layout = self.pointer(self.manager() + 0xF8)
        if self.kind(layout) != "EmojiLayout":
            return []
        names = set()
        entries = []
        for offset, basic in ((0x20, True), (0x18, False)):
            sprites = self.pointer(layout + offset)
            array = self.pointer(sprites + 0x10)
            size = self.number(sprites + 0x18)
            if self.kind(array) != "Sprite[]" or not 0 < size <= min(2000, self.number(array + 0x18)):
                continue
            data = self.read(array + 0x20, size * 8)
            for sprite, in POINTER.iter_unpack(data):
                native = self.pointer(sprite + 0x10)
                raw = self.read(self.pointer(native + 0x30), 128).partition(b"\0")[0]
                if not raw or len(raw) > 120 or not all(
                        ch in b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in raw):
                    continue
                name = raw.decode("ascii")
                if name in names:
                    continue
                label, sep, codepoints = name.rpartition("_")
                glyph = ""
                if sep and all(4 <= len(code) <= 6 for code in codepoints.split("-")):
                    try:
                        glyph = "".join(chr(int(code, 16)) for code in codepoints.split("-"))
                        glyph.encode("utf-8")
                    except (ValueError, UnicodeError):
                        glyph = ""
                entries.append({"name": name, "label": (label if glyph else name).replace("-", " "),
                                "glyph": glyph, "basic": basic})
                names.add(name)
        return entries

    def input_text(self, conversation):
        return self.string(self.pointer(conversation.input + 0x218))

    def input_focused(self, conversation):
        state = self.number(conversation.input + 0x268, 1)
        if state not in (0, 1):
            raise RuntimeError("Le canal actif a changé ou n’est plus visible.")
        return state == 1
