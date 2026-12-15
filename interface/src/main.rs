#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod atlas;
mod fenetre;
mod langue;
mod molette;
mod reglages;
mod resize;
mod saisie;
mod smileys;

use eframe::egui::*;
use langue::Language;
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, HashSet},
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc::{self, Receiver},
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::HWND,
    UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowRect, IsIconic, SW_MINIMIZE, SW_RESTORE, SetForegroundWindow,
        ShowWindow,
    },
};

const INITIAL_SIZE: Vec2 = vec2(524.0, 495.0);
const MIN_SIZE: Vec2 = vec2(466.0, 360.0);
const VERSION: &str = env!("THREEDXTRAD_VERSION");
const MAX_SIZE: Vec2 = vec2(980.0, 860.0);
const TAB_WIDTH: f32 = 146.0;
const TAB_GAP: f32 = 6.0;
const TAB_HEIGHT: f32 = 26.0;
const TAB_SPACING: f32 = 4.0;
const TAB_TOP: f32 = 14.0;
const TITLE: &str = "3dxtrad";
const INK: Color32 = Color32::from_rgb(248, 239, 249);
const MUTED: Color32 = Color32::from_rgb(194, 173, 198);
const PINK: Color32 = Color32::from_rgb(244, 180, 218);
const MINT: Color32 = Color32::from_rgb(145, 244, 209);
const AMBER: Color32 = Color32::from_rgb(255, 190, 123);
const EMOTE_INK: Color32 = Color32::from_rgb(219, 171, 255);
const ROLL_INK: Color32 = Color32::from_rgb(255, 224, 112);
const SURFACE: Color32 = Color32::from_rgb(47, 36, 55);
const BORDER: Color32 = Color32::from_rgb(90, 67, 96);
const PADDING: i8 = 12;
const OPENAI_MODELS: &[(&str, &str)] = &[
    ("gpt-6.2-sol", "GPT-6.2 Sol"),
    ("gpt-6.2-astra", "GPT-6.2 Astra"),
    ("gpt-6.1-terra", "GPT-6.1 Terra"),
    ("gpt-6.1-sol", "GPT-6.1 Sol"),
    ("gpt-6-luna", "GPT-6 Luna"),
    ("gpt-6-sol", "GPT-6 Sol"),
    ("gpt-6-astra", "GPT-6 Astra"),
    ("gpt-5.6-sol", "GPT-5.6 Sol"),
    ("gpt-5.6-terra", "GPT-5.6 Terra"),
    ("gpt-5.6-luna", "GPT-5.6 Luna"),
    ("gpt-5.4-mini", "GPT-5.4 mini"),
    ("gpt-5.4", "GPT-5.4"),
];

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(untagged)]
enum ChatText {
    Plain(String),
    Runs(Vec<(Option<String>, String)>),
}

impl From<&str> for ChatText {
    fn from(value: &str) -> Self {
        Self::Plain(value.to_owned())
    }
}

#[derive(Clone, Deserialize)]
struct QuotedMessage {
    author: String,
    time: String,
    text: ChatText,
}

#[derive(Clone, Deserialize)]
struct Message {
    id: String,
    author: String,
    time: String,
    text: ChatText,
    #[serde(default)]
    incoming: bool,
    #[serde(default)]
    translation: Option<ChatText>,
    #[serde(default)]
    kind: MessageKind,
    #[serde(default)]
    quote: Option<QuotedMessage>,
    #[serde(default)]
    quotable: bool,
}

#[derive(Clone, Copy, PartialEq, Eq, Default, Deserialize)]
#[serde(rename_all = "snake_case")]
enum MessageKind {
    #[default]
    Chat,
    Emote,
    Roll,
}

impl Message {
    fn can_translate(&self) -> bool {
        self.incoming && self.kind != MessageKind::Roll && self.translation.is_none()
    }
}

#[derive(Clone, Copy)]
enum ChatMenuAction {
    Quote,
    Profile,
    Copy,
    CopyOriginal,
}

fn chat_menu(
    response: &Response,
    panel: Rect,
    can_quote: bool,
    can_profile: bool,
    copy: Option<bool>,
    language: Language,
) -> Option<ChatMenuAction> {
    let width = 154.0;
    let anchor = pos2(
        response.rect.left().clamp(
            panel.left() + 6.0,
            (panel.right() - width - 18.0).max(panel.left() + 6.0),
        ),
        response.rect.bottom(),
    );
    Popup::context_menu(response)
        .anchor(anchor)
        .width(width)
        .show(|ui| {
            let selected = if can_quote && ui.button(language.text("Répondre en citant")).clicked()
            {
                Some(ChatMenuAction::Quote)
            } else if can_profile && ui.button(language.text("Voir le profil")).clicked() {
                Some(ChatMenuAction::Profile)
            } else if copy.is_some() && ui.button(language.text("Copier le texte")).clicked() {
                Some(ChatMenuAction::Copy)
            } else if copy == Some(true)
                && ui.button(language.text("Copier le texte du jeu")).clicked()
            {
                Some(ChatMenuAction::CopyOriginal)
            } else {
                None
            };
            if selected.is_some() {
                ui.close();
            }
            selected
        })
        .and_then(|menu| menu.inner)
}

#[derive(Clone, Deserialize)]
struct GameEmoji {
    name: String,
    label: String,
    glyph: String,
    basic: bool,
}

impl GameEmoji {
    fn caption(&self) -> &str {
        if self.glyph.is_empty() {
            &self.label
        } else {
            self.glyph.trim_end_matches('\u{fe0f}')
        }
    }
}

#[derive(Deserialize)]
struct ChatTab {
    key: String,
    name: String,
    #[serde(default)]
    local: bool,
    #[serde(default = "available_by_default")]
    available: bool,
    #[serde(default)]
    partner_language: Option<Language>,
    live: bool,
    #[serde(default)]
    live_error: String,
    #[serde(default)]
    translating: Vec<String>,
    #[serde(default)]
    messages: Vec<Message>,
}

fn available_by_default() -> bool {
    true
}

#[derive(Deserialize)]
struct ChatDelta {
    #[serde(flatten)]
    tab: ChatTab,
    #[serde(default)]
    reset: bool,
    order: Option<Vec<String>>,
    #[serde(default)]
    removed: Vec<String>,
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Hash, Deserialize, serde::Serialize)]
enum Game {
    #[default]
    #[serde(rename = "3dxchat")]
    Chat,
    #[serde(rename = "match3d")]
    Match,
}

impl Game {
    fn message(self, language: Language, text: &str) -> String {
        let label = language.message(text);
        match self {
            Self::Chat => label,
            Self::Match => label.replace("3DXChat", "Match3D Reborn"),
        }
    }
}

#[derive(Clone, Deserialize)]
struct Settings {
    #[serde(default)]
    game: Game,
    provider: String,
    model: String,
    has_key: bool,
    cloud_backlog: bool,
    #[serde(default)]
    tabs_side: TabSide,
    #[serde(default = "local_flash_default")]
    local_unread_flash: bool,
    #[serde(default)]
    appearance: Appearance,
    #[serde(default)]
    reply_tone: ReplyTone,
    #[serde(default)]
    language: Language,
    #[serde(default = "default_partner_language")]
    partner_language: Language,
}

fn default_partner_language() -> Language {
    Language::En
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Deserialize, serde::Serialize)]
#[serde(rename_all = "lowercase")]
enum ReplyTone {
    Short,
    #[default]
    Natural,
    Casual,
    Formal,
}

#[derive(Clone, Deserialize, serde::Serialize)]
#[serde(default)]
struct Appearance {
    panel: [u8; 3],
    accent: [u8; 3],
    incoming: [u8; 3],
    outgoing: [u8; 3],
    opacity: u8,
}

impl Default for Appearance {
    fn default() -> Self {
        Self {
            panel: [26, 22, 34],
            accent: [236, 176, 223],
            incoming: [52, 46, 63],
            outgoing: [102, 63, 109],
            opacity: 89,
        }
    }
}

fn rgb([r, g, b]: [u8; 3]) -> Color32 {
    Color32::from_rgb(r, g, b)
}

fn text_on(color: Color32) -> Color32 {
    let channel = |value: u8| {
        let value = f32::from(value) / 255.0;
        if value <= 0.04045 {
            value / 12.92
        } else {
            ((value + 0.055) / 1.055).powf(2.4)
        }
    };
    let luminance =
        0.2126 * channel(color.r()) + 0.7152 * channel(color.g()) + 0.0722 * channel(color.b());
    if luminance > 0.179 {
        Color32::BLACK
    } else {
        Color32::WHITE
    }
}

impl Appearance {
    fn background(&self) -> Color32 {
        let [r, g, b] = self.panel;
        Color32::from_rgba_unmultiplied(
            r,
            g,
            b,
            (u16::from(self.opacity.clamp(40, 100)) * 255 / 100) as u8,
        )
    }

    fn ink(&self) -> Color32 {
        text_on(rgb(self.panel))
    }
}

fn local_flash_default() -> bool {
    true
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Deserialize, serde::Serialize)]
#[serde(rename_all = "lowercase")]
enum TabSide {
    Left,
    #[default]
    Right,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            game: Game::Chat,
            provider: "local".into(),
            model: "gpt-5.4-mini".into(),
            has_key: false,
            cloud_backlog: false,
            tabs_side: TabSide::Right,
            local_unread_flash: local_flash_default(),
            appearance: Appearance::default(),
            reply_tone: ReplyTone::default(),
            language: Language::Fr,
            partner_language: default_partner_language(),
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
enum Event {
    Chats {
        active: String,
        hwnd: isize,
        tabs: Vec<ChatTab>,
        #[serde(default)]
        live_blocked: String,
    },
    ChatDelta {
        active: String,
        hwnd: isize,
        live_blocked: String,
        keys: Vec<String>,
        tabs: Vec<ChatDelta>,
    },
    Settings {
        saved: bool,
        #[serde(flatten)]
        options: Settings,
    },
    GameTab {
        key: String,
    },
    SettingsError {
        text: String,
    },
    UpdateChecked {
        #[serde(flatten)]
        result: UpdateResult,
    },
    UpdateProgress {
        received: u64,
        total: u64,
    },
    Notice {
        text: String,
    },
    Emojis {
        entries: Vec<GameEmoji>,
    },
    #[serde(skip)]
    EmojiSheet {
        hwnd: isize,
        sheet: Box<atlas::Sheet>,
    },
    Commit {
        key: String,
        hwnd: isize,
    },
    Failed {
        text: String,
        #[serde(default)]
        reopen: bool,
    },
    AwaitingSend {
        key: String,
        dispatch: u64,
    },
    SendUncertain {
        key: String,
        dispatch: u64,
    },
    Sent {
        dispatch: u64,
    },
    Open,
    Offline,
}

struct Bridge {
    child: Child,
    commands: mpsc::SyncSender<Value>,
    events: Receiver<Event>,
}

impl Bridge {
    fn start(folder: &Path, wake: impl Fn() + Clone + Send + 'static) -> std::io::Result<Self> {
        let runtime = folder.join("runtime");
        let (python, script) = if runtime.join("service.py").is_file() {
            (
                runtime.join("python/python.exe"),
                runtime.join("service.py"),
            )
        } else {
            (
                folder.join(".venv/Scripts/python.exe"),
                folder.join("service.py"),
            )
        };
        let mut child = Command::new(python)
            .arg("-X")
            .arg("utf8")
            .arg(script)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .creation_flags(0x08000000)
            .spawn()?;
        let mut stdin = child.stdin.take().expect("piped stdin");
        let stream = child.stdout.take().expect("piped stdout");
        let (send, events) = mpsc::sync_channel(256);
        // A busy or stalled engine must not block the window's message loop.
        let (commands, writes) = mpsc::sync_channel::<Value>(64);
        let failed = send.clone();
        let wake_on_error = wake.clone();
        thread::spawn(move || {
            for command in writes {
                let mut line = command.to_string();
                line.push('\n');
                if stdin.write_all(line.as_bytes()).is_err() {
                    if failed.send(Event::Offline).is_ok() {
                        wake_on_error();
                    }
                    break;
                }
            }
        });
        thread::spawn(move || {
            let mut last_game = 0;
            for line in BufReader::new(stream).lines().map_while(Result::ok) {
                if let Ok(event) = serde_json::from_str(&line) {
                    let hwnd = match &event {
                        Event::ChatDelta { hwnd, .. } | Event::Chats { hwnd, .. } => *hwnd,
                        _ => last_game,
                    };
                    if send.send(event).is_err() {
                        return;
                    }
                    wake();
                    if hwnd != last_game {
                        last_game = hwnd;
                        if hwnd != 0 {
                            let ready = send.clone();
                            let notify = wake.clone();
                            let _ = thread::Builder::new().name("3dxtrad-emoji".into()).spawn(
                                move || {
                                    if let Some(sheet) = atlas::read(hwnd)
                                        && ready
                                            .send(Event::EmojiSheet {
                                                hwnd,
                                                sheet: Box::new(sheet),
                                            })
                                            .is_ok()
                                    {
                                        notify();
                                    }
                                },
                            );
                        }
                    }
                }
            }
            let _ = send.send(Event::Offline);
            wake();
        });
        Ok(Self {
            child,
            commands,
            events,
        })
    }

    fn send(&mut self, data: Value) -> std::io::Result<()> {
        self.commands.try_send(data).map_err(std::io::Error::other)
    }
}

impl Drop for Bridge {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct SentDraft {
    text: String,
    emojis: Vec<GameEmoji>,
    quote: Option<Message>,
}

enum GameAction {
    Profile {
        key: String,
        message: Option<String>,
    },
    Send {
        key: String,
    },
}

struct Handoff {
    action: GameAction,
    game: HWND,
    started: Instant,
    attempts: u8,
}

#[derive(Debug, PartialEq)]
enum FocusStep {
    Wait,
    Activate,
    Ready,
    Cancel,
}

fn focus_step(active: HWND, panel: HWND, game: HWND, elapsed: Duration, attempts: u8) -> FocusStep {
    if game.is_null() || (!active.is_null() && active != game && active != panel) {
        return FocusStep::Cancel;
    }
    if elapsed >= Duration::from_millis(650) {
        return FocusStep::Cancel;
    }
    if active == game {
        return FocusStep::Ready;
    }
    if active == panel
        && attempts < 2
        && elapsed >= Duration::from_millis(25 + 150 * u64::from(attempts))
    {
        return FocusStep::Activate;
    }
    FocusStep::Wait
}

// Reserve an entire run of off-screen messages as one item. Keep the same
// automatic widget IDs as if every row had been laid out individually.
fn reserve_rows(ui: &mut Ui, width: f32, count: usize, height_with_spacing: f32) -> Rect {
    ui.skip_ahead_auto_ids(count - 1);
    ui.allocate_space(vec2(
        width,
        height_with_spacing - ui.spacing().item_spacing.y,
    ))
    .1
}

impl Panel {
    fn message_quote(
        &self,
        ui: &mut Ui,
        author: &str,
        time: &str,
        text: &ChatText,
        fill: Color32,
        ink: Color32,
    ) {
        let accent = fill.lerp_to_gamma(ink, 0.60).lerp_to_gamma(AMBER, 0.30);
        let quote_fill = fill.lerp_to_gamma(ink, 0.09);
        let width = ui.available_width();
        let quote = Frame::new()
            .fill(quote_fill)
            .corner_radius(6)
            .inner_margin(Margin {
                left: 9,
                right: 7,
                top: 4,
                bottom: 5,
            })
            .show(ui, |ui| {
                ui.set_min_width((width - 16.0).max(0.0));
                ui.spacing_mut().item_spacing.y = 1.0;
                let heading = if time.is_empty() {
                    author.to_owned()
                } else {
                    format!("{author}  {time}")
                };
                ui.add(
                    Label::new(RichText::new(heading).size(10.5).strong().color(accent)).truncate(),
                );
                let mut style = TextFormat::simple(FontId::proportional(12.0), text_on(quote_fill));
                style.italics = true;
                self.bubble_text(text, "", style).show(ui, true);
            });
        let rect = quote.response.rect;
        ui.painter().line_segment(
            [
                rect.left_top() + vec2(3.0, 5.0),
                rect.left_bottom() + vec2(3.0, -5.0),
            ],
            Stroke::new(2.0_f32, accent),
        );
    }
}

#[derive(Clone, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case")]
enum UpdateResult {
    Current,
    Available {
        version: String,
        url: String,
        can_install: bool,
    },
    Ready {
        path: PathBuf,
    },
    Error {
        text: String,
    },
}

#[derive(Default)]
enum UpdateState {
    #[default]
    Idle,
    Checking,
    Downloading {
        release: UpdateResult,
        received: u64,
        total: u64,
    },
    Installing,
    Result(UpdateResult),
}

impl UpdateState {
    fn pending(&self) -> bool {
        matches!(
            self,
            Self::Checking | Self::Downloading { .. } | Self::Installing
        )
    }

    fn available(&self) -> bool {
        matches!(self, Self::Result(UpdateResult::Available { .. }))
    }
}

#[derive(Default)]
struct WindowDrafts {
    texts: HashMap<String, String>,
    emojis: HashMap<String, Vec<GameEmoji>>,
    quotes: HashMap<String, Message>,
    uncertain: HashMap<String, Vec<SentDraft>>,
}

struct Panel {
    saved_drafts: HashMap<(Game, isize), WindowDrafts>,
    bridge: Option<Bridge>,
    hwnd: HWND,
    game: HWND,
    chat: String,
    active_chat: String,
    last_game_tab: String,
    tabs: Vec<ChatTab>,
    closed_tabs: HashSet<String>,
    unread: HashMap<String, HashSet<String>>,
    reading_history: HashSet<String>,
    jump_to_latest: bool,
    name: String,
    local: bool,
    row_layouts: HashMap<String, HashMap<String, f32>>,
    handoff: Option<Handoff>,
    send_request: Option<String>,
    dispatched: HashMap<u64, (String, SentDraft)>,
    uncertain: HashMap<String, Vec<SentDraft>>,
    drafts: HashMap<String, String>,
    emoji_drafts: HashMap<String, Vec<GameEmoji>>,
    quote_drafts: HashMap<String, Message>,
    emojis: Vec<GameEmoji>,
    atlas: Option<atlas::Atlas>,
    emoji_open: bool,
    emoji_query: String,
    emoji_extras: bool,
    live_blocked: String,
    settings: Settings,
    settings_form: Option<Settings>,
    settings_page: reglages::Page,
    api_key: String,
    forget_key: bool,
    saving_settings: bool,
    settings_error: String,
    updates: UpdateState,
    last_update_check: Option<std::time::Instant>,
    update_error: String,
    live: bool,
    notice: String,
    draft: String,
    draft_chat: String,
    focus_entry: bool,
    busy: bool,
    hidden: bool,
    wheel: molette::Wheel,
    saved_window: Option<String>,
}

fn button(
    ui: &mut Ui,
    label: &str,
    tooltip: &str,
    size: [f32; 2],
    fill: Color32,
    ink: Color32,
) -> Response {
    ui.add_sized(
        size,
        Button::new(RichText::new(label).size(14.0).color(ink))
            .fill(fill)
            .stroke(Stroke::NONE)
            .corner_radius(8),
    )
    .on_hover_text(tooltip)
}

fn translate_icon(ui: &mut Ui, queued: bool, language: Language) -> Response {
    let label = if queued {
        language.text("Traduction en cours…")
    } else {
        language.text("Traduire ce message")
    };
    let response = ui
        .add_enabled(
            !queued,
            Button::new("")
                .min_size(vec2(24.0, 24.0))
                .fill(SURFACE)
                .corner_radius(7),
        )
        .on_hover_text(label);
    response.widget_info(|| WidgetInfo::labeled(WidgetType::Button, !queued, label));
    if queued {
        Spinner::new()
            .size(12.0)
            .color(MUTED)
            .paint_at(ui, response.rect.shrink(5.0));
    } else {
        let center = response.rect.center();
        let painter = ui.painter();
        let stroke = Stroke::new(1.35_f32, if response.hovered() { INK } else { PINK });
        for (y, direction) in [(-2.6, 1.0), (2.6, -1.0)] {
            painter.line_segment([center + vec2(-4.6, y), center + vec2(4.6, y)], stroke);
            painter.line_segment(
                [
                    center + vec2(4.6 * direction, y),
                    center + vec2(1.8 * direction, y - 2.4 * direction),
                ],
                stroke,
            );
        }
    }
    response
}

fn live_pulse(painter: &Painter, center: Pos2, pulse: f32) {
    painter.circle_filled(center, 2.6, MINT);
    painter.circle_stroke(
        center,
        3.7 + 2.5 * pulse,
        Stroke::new(1.1_f32, MINT.gamma_multiply(0.65 - 0.37 * pulse)),
    );
}

impl Panel {
    fn partner_language(&self) -> Language {
        self.tabs
            .iter()
            .find(|tab| tab.key == self.chat)
            .and_then(|tab| tab.partner_language)
            .unwrap_or(self.settings.partner_language)
    }

    fn new(cc: &eframe::CreationContext<'_>, folder: &Path, demo: bool) -> Self {
        let hwnd = match cc.window_handle().map(|handle| handle.as_raw()) {
            Ok(RawWindowHandle::Win32(handle)) => handle.hwnd.get() as HWND,
            _ => std::ptr::null_mut(),
        };
        let ctx = cc.egui_ctx.clone();
        Self::start(
            hwnd,
            &cc.egui_ctx,
            folder,
            demo,
            cc.storage.and_then(|storage| storage.get_string("window")),
            move || ctx.request_repaint(),
        )
    }

    fn start(
        hwnd: HWND,
        ctx: &Context,
        folder: &Path,
        demo: bool,
        saved: Option<String>,
        wake: impl Fn() + Clone + Send + 'static,
    ) -> Self {
        resize::configure_window(hwnd);
        let mut visuals = Visuals::dark();
        visuals.override_text_color = Some(INK);
        visuals.widgets.inactive.bg_fill = SURFACE;
        visuals.widgets.hovered.bg_fill = Color32::from_rgb(75, 53, 78);
        visuals.selection.bg_fill = Color32::from_rgb(92, 63, 94);
        visuals.selection.stroke.color = INK;
        visuals.window_fill = SURFACE;
        ctx.set_visuals(visuals);
        let emoji_font =
            PathBuf::from(std::env::var_os("WINDIR").unwrap_or_else(|| "C:\\Windows".into()))
                .join("Fonts/seguiemj.ttf");
        if let Ok(data) = std::fs::read(emoji_font) {
            let mut fonts = FontDefinitions::default();
            fonts
                .font_data
                .insert("windows_emoji".into(), FontData::from_owned(data).into());
            let fallbacks = fonts.families.entry(FontFamily::Proportional).or_default();
            fallbacks.insert(fallbacks.len().min(1), "windows_emoji".into());
            ctx.set_fonts(fonts);
        }
        let mut panel = Self::empty(hwnd, saved);
        if demo {
            panel.load_demo();
        } else {
            match Bridge::start(folder, wake) {
                Ok(bridge) => panel.bridge = Some(bridge),
                Err(_) => panel.notice = "Moteur indisponible. Lance Installer.cmd.".into(),
            }
        }
        panel
    }

    fn empty(hwnd: HWND, saved_window: Option<String>) -> Self {
        Self {
            saved_drafts: HashMap::new(),
            bridge: None,
            hwnd,
            game: std::ptr::null_mut(),
            chat: String::new(),
            active_chat: String::new(),
            last_game_tab: String::new(),
            tabs: Vec::new(),
            closed_tabs: HashSet::new(),
            unread: HashMap::new(),
            reading_history: HashSet::new(),
            jump_to_latest: false,
            name: String::new(),
            local: false,
            row_layouts: HashMap::new(),
            handoff: None,
            send_request: None,
            dispatched: HashMap::new(),
            uncertain: HashMap::new(),
            drafts: HashMap::new(),
            emoji_drafts: HashMap::new(),
            quote_drafts: HashMap::new(),
            emojis: Vec::new(),
            atlas: None,
            emoji_open: false,
            emoji_query: String::new(),
            emoji_extras: false,
            live_blocked: String::new(),
            settings: Settings::default(),
            settings_form: None,
            settings_page: reglages::Page::default(),
            api_key: String::new(),
            forget_key: false,
            saving_settings: false,
            settings_error: String::new(),
            updates: UpdateState::default(),
            last_update_check: None,
            update_error: String::new(),
            live: false,
            notice: "Rejoins une room dans 3DXChat.".into(),
            draft: String::new(),
            draft_chat: String::new(),
            focus_entry: true,
            busy: false,
            hidden: false,
            wheel: molette::Wheel::default(),
            saved_window,
        }
    }

    fn load_demo(&mut self) {
        let panel = self;
        panel.emojis = [
            ("smiling-face-with-smiling-eyes_1F60A", "Sourire", "😊"),
            ("face-with-tears-of-joy_1F602", "Rire", "😂"),
            ("smiling-face-with-heart-eyes_1F60D", "Yeux en cœur", "😍"),
            ("winking-face_1F609", "Clin d’œil", "😉"),
            ("red-heart_2764", "Cœur", "❤️"),
        ]
        .into_iter()
        .map(|(name, label, glyph)| GameEmoji {
            name: name.into(),
            label: label.into(),
            glyph: glyph.into(),
            basic: true,
        })
        .collect();
        panel.chat = "demo".into();
        panel.active_chat = panel.chat.clone();
        panel.name = "Jamie".into();
        panel.notice.clear();
        let samples = [
            (
                true,
                "Hey, is this seat taken?",
                "Salut, cette place est libre ?",
            ),
            (false, "Go ahead, I'm saving you a seat.", ""),
            (
                true,
                "Thanks! Do you come here often?",
                "Merci ! Tu viens souvent ici ?",
            ),
            (false, "Yeah, I like the music here.", ""),
            (
                true,
                "Should we meet by the bar after this song?",
                "On se retrouve près du bar après ce morceau ?",
            ),
            (false, "Sure, I'll be right there.", ""),
            (
                true,
                "I'll wait for you on the terrace.",
                "Je t’attends sur la terrasse.",
            ),
        ];
        let mut messages = Vec::new();
        for (index, (incoming, original, translation)) in samples.into_iter().enumerate() {
            let id = index.to_string();
            messages.push(Message {
                id,
                author: if incoming { "Jamie" } else { "Moi" }.into(),
                time: format!("21:{:02}", 12 + index),
                text: original.into(),
                incoming,
                translation: (incoming && index < 3).then(|| translation.into()),
                kind: MessageKind::Chat,
                quotable: true,
                quote: (index == 5).then(|| QuotedMessage {
                    author: "Jamie".into(),
                    time: "21:16".into(),
                    text: "On se retrouve près du bar après ce morceau ?".into(),
                }),
            });
        }
        panel.tabs.push(ChatTab {
            key: "room-local".into(),
            available: true,
            name: "Local".into(),
            local: true,
            partner_language: None,
            live: false,
            live_error: String::new(),
            translating: Vec::new(),
            messages: messages.clone(),
        });
        panel.tabs.push(ChatTab {
            key: panel.chat.clone(),
            available: true,
            name: panel.name.clone(),
            local: false,
            partner_language: None,
            live: false,
            live_error: String::new(),
            translating: Vec::new(),
            messages,
        });
        panel.tabs.push(ChatTab {
            key: "demo-2".into(),
            available: true,
            name: "Alex".into(),
            local: false,
            partner_language: None,
            live: true,
            live_error: String::new(),
            translating: Vec::new(),
            messages: vec![Message {
                id: "example".into(),
                author: "Alex".into(),
                time: "21:19".into(),
                text: "I'm at the bar.".into(),
                incoming: true,
                translation: Some("Je suis au bar.".into()),
                kind: MessageKind::Chat,
                quote: None,
                quotable: true,
            }],
        });
        panel
            .unread
            .insert("demo-2".into(), HashSet::from(["example".into()]));
        panel.select_chat(panel.chat.clone());
    }

    fn send(&mut self, mut command: Value) -> bool {
        if command["action"] != "settings" {
            command["game"] = json!(self.settings.game);
            command["window"] = json!(self.game as isize);
        }
        let sent = self
            .bridge
            .as_mut()
            .is_some_and(|bridge| bridge.send(command).is_ok());
        if !sent {
            self.notice = "Le moteur de traduction est indisponible.".into();
            self.busy = false;
        }
        sent
    }

    fn open(&mut self, ctx: &Context) {
        self.hidden = false;
        self.focus_entry = true;
        unsafe {
            ShowWindow(self.hwnd, SW_RESTORE);
            SetForegroundWindow(self.hwnd);
        }
        ctx.send_viewport_cmd(ViewportCommand::Focus);
    }

    fn hide(&mut self) {
        self.hidden = true;
        self.wheel.clear();
        unsafe {
            ShowWindow(self.hwnd, SW_MINIMIZE);
            if !self.game.is_null() {
                SetForegroundWindow(self.game);
            }
        }
    }

    fn open_player_profile(&mut self, key: &str, message: Option<&str>) {
        if self.busy || self.handoff.is_some() || self.game.is_null() || self.bridge.is_none() {
            return;
        }
        self.notice.clear();
        self.handoff = Some(Handoff {
            action: GameAction::Profile {
                key: key.to_owned(),
                message: message.map(str::to_owned),
            },
            game: self.game,
            started: Instant::now(),
            attempts: 0,
        });
    }

    fn advance_handoff(&mut self, ctx: &Context) {
        let Some(mut pending) = self.handoff.take() else {
            return;
        };
        let active = unsafe { GetForegroundWindow() };
        let step = if self.game != pending.game || self.hidden {
            FocusStep::Cancel
        } else {
            focus_step(
                active,
                self.hwnd,
                pending.game,
                pending.started.elapsed(),
                pending.attempts,
            )
        };
        match step {
            FocusStep::Activate | FocusStep::Wait => {
                if step == FocusStep::Activate {
                    // Closing a context menu can reclaim focus in the click frame.
                    // Defer until that frame has finished, then verify the switch.
                    unsafe {
                        if IsIconic(pending.game) != 0 {
                            ShowWindow(pending.game, SW_RESTORE);
                        }
                        SetForegroundWindow(pending.game);
                    }
                    pending.attempts += 1;
                }
                self.handoff = Some(pending);
                ctx.request_repaint_after(Duration::from_millis(15));
            }
            FocusStep::Ready => match pending.action {
                GameAction::Profile { key, message } => {
                    self.send(json!({"action": "profile", "key": key, "id": message, "panel": self.hwnd as isize}));
                }
                GameAction::Send { key } => {
                    if !self.send(json!({"action": "commit", "key": key})) {
                        self.send_request = None;
                    }
                }
            },
            FocusStep::Cancel => match pending.action {
                GameAction::Profile { .. } => {
                    self.notice = "3DXChat doit être au premier plan pour ouvrir un profil.".into();
                }
                GameAction::Send { .. } => {
                    self.send(json!({"action": "cancel"}));
                    self.busy = false;
                    self.send_request = None;
                    self.notice = "Reviens au panneau pour envoyer ce brouillon.".into();
                }
            },
        }
    }

    fn chat_available(&self) -> bool {
        self.tabs
            .iter()
            .any(|tab| tab.key == self.chat && tab.available)
    }

    fn select_chat(&mut self, key: String) {
        if self.chat != key {
            self.jump_to_latest = false;
            self.emoji_open = false;
            if !self.chat.is_empty() {
                self.drafts
                    .insert(self.chat.clone(), std::mem::take(&mut self.draft));
            }
            self.notice.clear();
            self.chat = key;
            self.draft = self.drafts.remove(&self.chat).unwrap_or_default();
            self.draft_chat = if self.draft.trim().is_empty() {
                String::new()
            } else {
                self.chat.clone()
            };
        }
        if let Some(tab) = self.tabs.iter().find(|tab| tab.key == self.chat) {
            self.name = tab.name.clone();
            self.local = tab.local;
            self.live = tab.live;
        } else {
            self.name.clear();
            self.local = false;
            self.live = false;
        }
    }

    fn show_settings(&mut self) {
        self.settings_form = Some(self.settings.clone());
        self.settings_page = reglages::Page::default();
        self.api_key.clear();
        self.forget_key = false;
        self.settings_error.clear();
    }

    fn close_settings(&mut self) {
        self.settings_form = None;
        self.api_key.clear();
        self.forget_key = false;
        self.settings_error.clear();
    }

    fn check_updates(&mut self) {
        if self.updates.pending() {
            return;
        }
        self.last_update_check = Some(std::time::Instant::now());
        self.update_error.clear();
        self.update_request(
            json!({"action": "check_update", "version": VERSION}),
            UpdateState::Checking,
        );
    }

    fn download_update(&mut self) {
        if let UpdateState::Result(
            release @ UpdateResult::Available {
                version,
                can_install: true,
                ..
            },
        ) = &self.updates
        {
            let command =
                json!({"action": "download_update", "version": VERSION, "expected": version});
            self.update_error.clear();
            if self
                .bridge
                .as_mut()
                .is_some_and(|bridge| bridge.send(command).is_ok())
            {
                self.updates = UpdateState::Downloading {
                    release: release.clone(),
                    received: 0,
                    total: 0,
                };
            } else {
                self.update_error = "Le moteur de 3dxtrad est indisponible.".into();
            }
        }
    }

    fn update_request(&mut self, command: Value, pending: UpdateState) {
        self.updates = if self
            .bridge
            .as_mut()
            .is_some_and(|bridge| bridge.send(command).is_ok())
        {
            pending
        } else {
            UpdateState::Result(UpdateResult::Error {
                text: "Le moteur de 3dxtrad est indisponible.".into(),
            })
        };
    }

    fn launch_update(installer: &Path) -> std::io::Result<()> {
        let exe = std::env::current_exe()?;
        let root = exe.parent().expect("application directory");
        Command::new(installer)
            .arg(format!("/UPDATEPID={}", std::process::id()))
            // NSIS requires this as the final argument with no surrounding quotes.
            .raw_arg(format!("/D={}", root.display()))
            .spawn()?;
        Ok(())
    }

    fn sync_closed_tabs(&mut self) {
        if self.bridge.is_some() {
            self.send(json!({"action": "watch_closed_tabs", "keys": self.closed_tabs}));
        }
    }

    fn reopen_chat(&mut self, key: &str) -> bool {
        if !self.closed_tabs.remove(key) {
            return false;
        }
        self.sync_closed_tabs();
        true
    }

    fn preferred_chat(&self, active: &str) -> String {
        let visible = |tab: &&ChatTab| !self.closed_tabs.contains(&tab.key);
        self.tabs
            .iter()
            .filter(visible)
            .find(|tab| tab.key == active)
            .or_else(|| self.tabs.iter().filter(visible).find(|tab| tab.available))
            .or_else(|| self.tabs.iter().find(visible))
            .map(|tab| tab.key.clone())
            .unwrap_or_default()
    }

    fn close_chat(&mut self, key: String) {
        if self.busy || !self.tabs.iter().any(|tab| tab.key == key && !tab.local) {
            return;
        }
        self.closed_tabs.insert(key.clone());
        if self.active_chat == key {
            self.last_game_tab.clone_from(&key);
        }
        self.sync_closed_tabs();
        if self.chat == key {
            self.select_chat(self.preferred_chat(&self.active_chat));
        }
    }

    fn pulses_for_unread(&self, tab: &ChatTab) -> bool {
        (!tab.local || self.settings.local_unread_flash) && self.unread.contains_key(&tab.key)
    }

    fn update_unread(&mut self, tabs: &[ChatTab]) {
        self.unread.retain(|key, ids| {
            let Some(tab) = tabs.iter().find(|tab| &tab.key == key) else {
                return false;
            };
            ids.retain(|id| tab.messages.iter().any(|message| &message.id == id));
            !ids.is_empty()
        });
        if self.tabs.is_empty() {
            return;
        }
        for tab in tabs {
            let previous = self.tabs.iter().find(|old| old.key == tab.key);
            if let Some(previous) = previous {
                let last = previous.messages.last().map(|message| &message.id);
                if last == tab.messages.last().map(|message| &message.id) {
                    continue;
                }
                let start = last
                    .and_then(|id| tab.messages.iter().rposition(|message| &message.id == id))
                    .map_or(0, |index| index + 1);
                for message in tab.messages[start..].iter().filter(|message| {
                    message.incoming && !previous.messages.iter().any(|old| old.id == message.id)
                }) {
                    self.unread
                        .entry(tab.key.clone())
                        .or_default()
                        .insert(message.id.clone());
                }
            } else if let Some(message) = tab.messages.last().filter(|message| message.incoming) {
                self.unread
                    .entry(tab.key.clone())
                    .or_default()
                    .insert(message.id.clone());
            }
        }
    }

    fn apply_chat_delta(&mut self, keys: Vec<String>, changes: Vec<ChatDelta>) -> Vec<ChatTab> {
        let had_tabs = !self.tabs.is_empty();
        let open: HashSet<_> = keys.iter().collect();
        if self.tabs.iter().any(|tab| !open.contains(&tab.key)) {
            self.row_layouts.retain(|key, _| open.contains(key));
            self.reading_history.retain(|key| open.contains(key));
        }
        let mut current: HashMap<_, _> = std::mem::take(&mut self.tabs)
            .into_iter()
            .map(|tab| (tab.key.clone(), tab))
            .collect();
        self.unread.retain(|key, _| keys.contains(key));
        for ChatDelta {
            mut tab,
            reset,
            order,
            removed,
        } in changes
        {
            if reset {
                self.row_layouts.remove(&tab.key);
                if tab.local {
                    self.quote_drafts.remove(&tab.key);
                }
            } else if let Some(layouts) = self.row_layouts.get_mut(&tab.key) {
                for row in &tab.messages {
                    layouts.remove(&row.id);
                }
                for id in removed {
                    layouts.remove(&id);
                }
            }
            let unread = self.unread.entry(tab.key.clone()).or_default();
            if let Some(previous) = current.remove(&tab.key) {
                if reset {
                    unread.clear();
                    self.reading_history.remove(&tab.key);
                    if let Some(last) = tab.messages.last().filter(|row| row.incoming) {
                        unread.insert(last.id.clone());
                    }
                } else {
                    let mut messages = previous.messages;
                    if let Some(order) = order {
                        let new_positions: HashMap<_, _> = order
                            .iter()
                            .enumerate()
                            .map(|(index, id)| (id, index))
                            .collect();
                        let first_new = messages
                            .iter()
                            .rev()
                            .find_map(|row| new_positions.get(&row.id))
                            .map_or(0, |index| index + 1);
                        let mut rows: HashMap<_, _> = messages
                            .into_iter()
                            .map(|row| (row.id.clone(), row))
                            .collect();
                        let tail: HashSet<_> = order[first_new..].iter().collect();
                        for row in tab.messages.drain(..) {
                            if row.incoming && !rows.contains_key(&row.id) && tail.contains(&row.id)
                            {
                                unread.insert(row.id.clone());
                            } else if !row.incoming {
                                unread.remove(&row.id);
                            }
                            rows.insert(row.id.clone(), row);
                        }
                        let kept: HashSet<_> = order.iter().collect();
                        unread.retain(|id| kept.contains(id));
                        messages = order.iter().filter_map(|id| rows.remove(id)).collect();
                    } else {
                        for row in tab.messages.drain(..) {
                            if let Some(previous) =
                                messages.iter_mut().rfind(|old| old.id == row.id)
                            {
                                if !row.incoming {
                                    unread.remove(&row.id);
                                }
                                *previous = row;
                            } else {
                                if row.incoming {
                                    unread.insert(row.id.clone());
                                }
                                messages.push(row);
                            }
                        }
                    }
                    tab.messages = messages;
                }
                current.insert(tab.key.clone(), tab);
            } else {
                if had_tabs && let Some(last) = tab.messages.last().filter(|row| row.incoming) {
                    unread.insert(last.id.clone());
                }
                current.insert(tab.key.clone(), tab);
            }
        }
        self.unread.retain(|_, unread| !unread.is_empty());
        keys.iter().filter_map(|key| current.remove(key)).collect()
    }

    fn sync_chats(
        &mut self,
        active: String,
        hwnd: isize,
        live_blocked: String,
        tabs: Vec<ChatTab>,
        new_private: bool,
    ) {
        let reopened = if active.is_empty() || active == self.last_game_tab {
            false
        } else {
            self.last_game_tab.clone_from(&active);
            self.reopen_chat(&active)
        };
        let keep =
            tabs.iter().any(|tab| tab.key == self.chat) && !self.closed_tabs.contains(&self.chat);
        self.active_chat = active;
        self.tabs = tabs;
        let new_private_without_draft = new_private
            && self.draft.trim().is_empty()
            && !self.quote_drafts.contains_key(&self.chat)
            && self.emoji_drafts.get(&self.chat).is_none_or(Vec::is_empty);
        let key = if (reopened || new_private_without_draft) && !self.busy {
            self.active_chat.clone()
        } else if keep || self.send_request.is_some() {
            self.chat.clone()
        } else {
            self.preferred_chat(&self.active_chat)
        };
        self.live_blocked = live_blocked;
        debug_assert_eq!(self.game as isize, hwnd);
        self.select_chat(key);
        if !self.hidden && self.chat.is_empty() && self.draft.is_empty() && self.notice.is_empty() {
            self.notice = "Rejoins une room dans 3DXChat.".into();
        }
    }

    fn change_window(&mut self, hwnd: isize) {
        if self.game as isize == hwnd {
            return;
        }
        self.select_chat(String::new());
        if !self.game.is_null() {
            self.drafts.retain(|_, text| !text.is_empty());
            self.saved_drafts.insert(
                (self.settings.game, self.game as isize),
                WindowDrafts {
                    texts: std::mem::take(&mut self.drafts),
                    emojis: std::mem::take(&mut self.emoji_drafts),
                    quotes: std::mem::take(&mut self.quote_drafts),
                    uncertain: std::mem::take(&mut self.uncertain),
                },
            );
        }
        let drafts = self
            .saved_drafts
            .remove(&(self.settings.game, hwnd))
            .unwrap_or_default();
        self.drafts = drafts.texts;
        self.emoji_drafts = drafts.emojis;
        self.quote_drafts = drafts.quotes;
        self.uncertain = drafts.uncertain;
        self.atlas = None;
        self.game = hwnd as HWND;
        self.wheel.clear();
        self.tabs.clear();
        self.active_chat.clear();
        self.last_game_tab.clear();
        self.emoji_open = false;
        self.emojis.clear();
        self.closed_tabs.clear();
        self.row_layouts.clear();
        self.reading_history.clear();
        self.unread.clear();
        self.handoff = None;
        self.send_request = None;
        self.busy = false;
    }

    fn event(&mut self, ctx: &Context, event: Event) {
        match event {
            Event::Chats {
                active,
                hwnd,
                tabs,
                live_blocked,
            } => {
                self.change_window(hwnd);
                self.row_layouts.clear();
                self.update_unread(&tabs);
                let new_private_chat = tabs.iter().any(|tab| tab.key == active && !tab.local)
                    && !self.tabs.iter().any(|tab| tab.key == active);
                self.sync_chats(active, hwnd, live_blocked, tabs, new_private_chat);
            }
            Event::ChatDelta {
                active,
                hwnd,
                live_blocked,
                keys,
                tabs,
            } => {
                self.change_window(hwnd);
                let new_private_chat = tabs
                    .iter()
                    .any(|delta| delta.tab.key == active && !delta.tab.local)
                    && !self.tabs.iter().any(|tab| tab.key == active);
                let tabs = self.apply_chat_delta(keys, tabs);
                self.sync_chats(active, hwnd, live_blocked, tabs, new_private_chat);
            }
            Event::Settings { saved, options } => {
                if self.settings.game != options.game {
                    self.change_window(0);
                    self.notice = "Rejoins une room dans 3DXChat.".into();
                }
                self.settings = options;
                if saved {
                    self.close_settings();
                    self.saving_settings = false;
                }
            }
            Event::GameTab { key } => {
                if key == self.active_chat && self.reopen_chat(&key) && !self.busy {
                    self.select_chat(key);
                }
            }
            Event::SettingsError { text } => {
                self.saving_settings = false;
                self.settings_error = text;
            }
            Event::UpdateChecked { result } => {
                self.updates = match (std::mem::take(&mut self.updates), result) {
                    (UpdateState::Downloading { release, .. }, UpdateResult::Ready { path }) => {
                        if Self::launch_update(&path).is_ok() {
                            ctx.send_viewport_cmd(ViewportCommand::Close);
                            UpdateState::Installing
                        } else {
                            cleanup_update(path);
                            self.update_error = "Impossible de lancer l’installateur. Tu peux réessayer ou télécharger le fichier sur GitHub.".into();
                            UpdateState::Result(release)
                        }
                    }
                    (UpdateState::Downloading { release, .. }, UpdateResult::Error { text }) => {
                        self.update_error = text;
                        UpdateState::Result(release)
                    }
                    (_, result) => UpdateState::Result(result),
                };
            }
            Event::UpdateProgress { received, total } => {
                if let UpdateState::Downloading {
                    received: bytes,
                    total: size,
                    ..
                } = &mut self.updates
                {
                    *bytes = received;
                    *size = total;
                }
            }
            Event::Notice { text } => self.notice = text,
            Event::Emojis { entries } => {
                self.emojis = entries;
                self.row_layouts.clear();
            }
            Event::EmojiSheet { hwnd, sheet } => {
                if self.game == hwnd as HWND {
                    self.atlas = Some(atlas::Atlas::upload(ctx, *sheet));
                    self.row_layouts.clear();
                }
            }
            Event::Commit { key, hwnd } => {
                let game = hwnd as HWND;
                if key != self.chat
                    || self.send_request.as_ref() != Some(&key)
                    || !self.chat_available()
                    || game != self.game
                {
                    self.send(json!({"action": "cancel"}));
                    self.busy = false;
                    self.send_request = None;
                    self.notice = "Reviens au panneau pour envoyer ce brouillon.".into();
                    return;
                }
                self.handoff = Some(Handoff {
                    action: GameAction::Send { key },
                    game,
                    started: Instant::now(),
                    attempts: 0,
                });
            }
            Event::Failed { text, reopen } => {
                self.handoff = None;
                self.busy = false;
                self.send_request = None;
                self.notice = text;
                if reopen && !self.hidden && unsafe { GetForegroundWindow() } == self.game {
                    self.open(ctx);
                } else {
                    self.focus_entry = true;
                }
            }
            Event::AwaitingSend { key, dispatch } => {
                if self.send_request.as_ref() == Some(&key) && key == self.chat {
                    let draft = SentDraft {
                        text: std::mem::take(&mut self.draft),
                        emojis: self.emoji_drafts.remove(&key).unwrap_or_default(),
                        quote: self.quote_drafts.remove(&key),
                    };
                    self.dispatched.insert(dispatch, (key, draft));
                    self.draft_chat.clear();
                    self.send_request = None;
                    self.busy = false;
                    self.notice.clear();
                    if !self.hidden && unsafe { GetForegroundWindow() } == self.game {
                        self.open(ctx);
                    }
                }
            }
            Event::SendUncertain { key, dispatch } => {
                if let Some((channel, draft)) = self.dispatched.remove(&dispatch) {
                    debug_assert_eq!(channel, key);
                    self.uncertain.entry(channel).or_default().push(draft);
                }
            }
            Event::Sent { dispatch } => {
                self.dispatched.remove(&dispatch);
            }
            Event::Open => {
                if !self.busy && !self.active_chat.is_empty() {
                    let active = self.active_chat.clone();
                    self.reopen_chat(&active);
                    self.select_chat(active);
                }
                self.open(ctx);
            }
            Event::Offline => {
                self.busy = false;
                self.handoff = None;
                for (_, (key, draft)) in self.dispatched.drain() {
                    self.uncertain.entry(key).or_default().push(draft);
                }
                self.send_request = None;
                self.notice = "Le moteur est arrêté. Relance le traducteur.".into();
                if self.updates.pending() {
                    self.updates = UpdateState::Result(UpdateResult::Error {
                        text: "Le moteur de 3dxtrad est arrêté.".into(),
                    });
                }
            }
        }
    }

    fn reply_source(&self) -> String {
        let mut text = self.draft.trim().to_owned();
        // A dice command must reach the game without emoji markup.
        if !saisie::is_roll_command(&text)
            && let Some(emojis) = self.emoji_drafts.get(&self.chat)
        {
            for emoji in emojis {
                if !text.is_empty() {
                    text.push(' ');
                }
                text.push_str(&format!("<sprite name=\"{}\">", emoji.name));
            }
        }
        text
    }

    fn reply(&mut self) {
        let text = self.reply_source();
        if self.busy || self.handoff.is_some() || text.is_empty() {
            return;
        }
        if self.chat.is_empty()
            || !self.chat_available()
            || (!self.draft.trim().is_empty() && self.chat != self.draft_chat)
        {
            self.notice = "Ouvre la discussion choisie dans 3DXChat.".into();
            return;
        }
        self.emoji_open = false;
        let quote_id = self
            .quote_drafts
            .get(&self.chat)
            .map(|quote| quote.id.as_str());
        self.busy = self
            .send(json!({"action": "send", "text": text, "key": self.chat, "quote_id": quote_id}));
        if self.busy {
            self.send_request = Some(self.chat.clone());
        }
    }

    fn emoji_picker(&mut self, ui: &mut Ui) {
        let language = self.settings.language;
        let mut selected = None;
        Frame::new()
            .fill(SURFACE)
            .corner_radius(10)
            .inner_margin(Margin::same(9))
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.selectable_value(&mut self.emoji_extras, false, language.text("Émojis"));
                    ui.selectable_value(&mut self.emoji_extras, true, language.text("Extras"));
                    ui.add(
                        TextEdit::singleline(&mut self.emoji_query)
                            .hint_text(language.text("Rechercher…"))
                            .desired_width(165.0),
                    );
                });
                ui.add_space(5.0);
                let query = self.emoji_query.trim().to_lowercase();
                ScrollArea::vertical()
                    .id_salt(("game_emoji", self.emoji_extras))
                    .max_height(136.0)
                    .auto_shrink([false, true])
                    .show(ui, |ui| {
                        ui.horizontal_wrapped(|ui| {
                            for emoji in self.emojis.iter().filter(|emoji| {
                                emoji.basic != self.emoji_extras
                                    && (query.is_empty()
                                        || emoji.label.to_lowercase().contains(&query)
                                        || emoji.glyph.contains(&query))
                            }) {
                                let icon = self.atlas.as_ref().and_then(|a| a.lookup(&emoji.name));
                                let button = if let Some((id, uv)) = icon {
                                    Button::new(Image::new((id, Vec2::splat(23.0))).uv(uv))
                                } else if emoji.glyph.is_empty() {
                                    Button::new(RichText::new(emoji.caption()).size(11.0))
                                        .truncate()
                                } else {
                                    Button::new(RichText::new(emoji.caption()).size(19.0))
                                        .wrap_mode(TextWrapMode::Extend)
                                };
                                let width = if icon.is_none() && emoji.glyph.is_empty() {
                                    92.0
                                } else {
                                    34.0
                                };
                                let response = ui
                                    .add_sized(
                                        [width, 30.0],
                                        button.fill(Color32::from_rgb(62, 46, 70)).corner_radius(7),
                                    )
                                    .on_hover_text(&emoji.label);
                                if response.clicked() {
                                    selected = Some(emoji.clone());
                                }
                            }
                        });
                    });
            });
        if let Some(emoji) = selected {
            let selected = self.emoji_drafts.entry(self.chat.clone()).or_default();
            if selected.len() < 12 {
                selected.push(emoji);
            }
        }
    }

    fn translation_queue(&self) -> &[String] {
        self.tabs
            .iter()
            .find(|tab| tab.key == self.chat)
            .map_or(&[], |tab| tab.translating.as_slice())
    }

    fn messages(&self) -> &[Message] {
        self.tabs
            .iter()
            .find(|tab| tab.key == self.chat)
            .map_or(&[], |tab| tab.messages.as_slice())
    }

    fn translate_messages(&mut self, ids: Vec<String>) {
        if !ids.is_empty() {
            self.send(json!({"action": "translate_messages", "key": self.chat, "ids": ids}));
        }
    }

    fn conversation_thread(&mut self, ui: &mut Ui, height: f32) {
        let language = self.settings.language;
        let translate_enabled = language != self.partner_language();
        let mut profile = None;
        let mut reply_to = None;
        let mut translate = None;
        let jump = std::mem::take(&mut self.jump_to_latest);
        let tab = self.tabs.iter().find(|tab| tab.key == self.chat);
        let (messages, queued) = tab.map_or((&[][..], &[][..]), |tab| {
            (tab.messages.as_slice(), tab.translating.as_slice())
        });
        let mut layouts = std::mem::take(&mut self.row_layouts);
        let row_layouts = layouts.entry(self.chat.clone()).or_default();
        let appearance = &self.settings.appearance;
        let waiting = self.unread.contains_key(&self.chat) && !self.hidden;
        let mut latest_visible = false;
        let follow = !self.reading_history.contains(&self.chat);
        let (pointer, scroll_down, dragging) = ui.input(|input| {
            (
                input.pointer.hover_pos(),
                input.smooth_scroll_delta.y < 0.0,
                input.pointer.primary_down() || input.pointer.primary_released(),
            )
        });
        let output = ScrollArea::vertical()
            .id_salt((
                "conversation_thread",
                self.settings.game,
                self.game as isize,
                &self.chat,
            ))
            .max_height(height)
            .min_scrolled_height(0.0)
            .auto_shrink([false, false])
            .stick_to_bottom(follow || jump)
            .animated(!jump)
            .scroll_bar_visibility(scroll_area::ScrollBarVisibility::VisibleWhenNeeded)
            .show_viewport(ui, |ui, viewport| {
                ui.spacing_mut().item_spacing.y = 6.0;
                let width = ui.available_width() - 3.0;
                let mut last_row = None;
                let mut skipped = 0;
                let mut reserved = 0.0;
                let bounds = ui.clip_rect();
                for message in messages {
                    // A previous measurement remains a useful estimate after
                    // resize. Only shape text that is on screen or about to be.
                    let top = ui.cursor().top() + reserved;
                    let estimate = row_layouts.get(&message.id).copied().unwrap_or(45.0);
                    if top > bounds.bottom() + 80.0 || top + estimate < bounds.top() {
                        skipped += 1;
                        reserved += estimate + ui.spacing().item_spacing.y;
                        continue;
                    }
                    if skipped != 0 {
                        reserve_rows(ui, width, skipped, reserved);
                        skipped = 0;
                        reserved = 0.0;
                    }
                    let leading = message.incoming || message.author.is_empty();
                    let profile_area = ui.clip_rect();
                    let layout = Layout::top_down(if leading { Align::Min } else { Align::Max });
                    let row = ui.allocate_ui_with_layout(vec2(width, 0.0), layout, |ui| {
                        ui.horizontal(|ui| {
                            let heading = if message.kind == MessageKind::Chat
                                && leading
                                && !message.author.is_empty()
                            {
                                format!("{}  {}", message.author, message.time)
                            } else {
                                message.time.clone()
                            };
                            let translation = message.translation.as_ref();
                            let can_view_profile =
                                !self.busy && message.incoming && !message.author.is_empty();
                            let can_quote = !self.busy && message.quotable;
                            let (fill, ink) = match message.kind {
                                MessageKind::Chat => {
                                    let fill = rgb(if leading {
                                        appearance.incoming
                                    } else {
                                        appearance.outgoing
                                    });
                                    (fill, text_on(fill))
                                }
                                MessageKind::Emote => (Color32::from_rgb(52, 33, 67), EMOTE_INK),
                                MessageKind::Roll => (Color32::from_rgb(58, 46, 28), ROLL_INK),
                            };
                            let meta = fill.lerp_to_gamma(ink, 0.78);
                            let translated = translation.unwrap_or(&message.text);
                            let author = if message.kind != MessageKind::Chat {
                                message.author.as_str()
                            } else {
                                ""
                            };
                            let style = TextFormat::simple(FontId::proportional(14.0), ink);
                            let body = self.bubble_text(translated, author, style);
                            let meta_font = FontId::proportional(10.5);
                            let quote = message.quote.as_ref();
                            let bubble_width = ui.fonts_mut(|fonts| {
                                let body = fonts.layout_job(body.job.clone());
                                let caption =
                                    fonts.layout_no_wrap(heading.clone(), meta_font.clone(), meta);
                                let min = if quote.is_some() {
                                    (width * 0.55).clamp(35.0, 170.0)
                                } else {
                                    35.0
                                };
                                body.size()
                                    .x
                                    .max(caption.size().x)
                                    .clamp(min, (width * 0.73 - 22.0).max(120.0).max(min))
                            });
                            let bubble = Frame::new()
                                .fill(fill)
                                .corner_radius(CornerRadius {
                                    nw: 15,
                                    ne: 15,
                                    sw: if leading { 4 } else { 15 },
                                    se: if leading { 15 } else { 4 },
                                })
                                .inner_margin(Margin::symmetric(11, 7))
                                .show(ui, |ui| {
                                    ui.allocate_ui_with_layout(
                                        vec2(bubble_width + 1.0, 0.0),
                                        Layout::top_down(Align::Min),
                                        |ui| {
                                            ui.spacing_mut().item_spacing.y = 3.0;
                                            if !heading.is_empty() {
                                                ui.add(
                                                    Label::new(
                                                        RichText::new(heading)
                                                            .font(meta_font)
                                                            .color(meta),
                                                    )
                                                    .truncate(),
                                                );
                                            }
                                            if let Some(quote) = quote {
                                                self.message_quote(
                                                    ui,
                                                    &quote.author,
                                                    &quote.time,
                                                    &quote.text,
                                                    fill,
                                                    ink,
                                                );
                                                ui.add_space(2.0);
                                            }
                                            body.show(ui, false);
                                        },
                                    );
                                });
                            if !self.busy {
                                let hit = ui.interact(
                                    bubble.response.rect,
                                    ui.id().with(("message_profile", &message.id)),
                                    Sense::click(),
                                );
                                let different = message
                                    .translation
                                    .as_ref()
                                    .is_some_and(|t| t != &message.text);
                                let hit = if different {
                                    hit.on_hover_ui(|ui| {
                                        let style =
                                            TextFormat::simple(FontId::proportional(13.0), INK);
                                        self.bubble_text(&message.text, "", style).show(ui, false);
                                    })
                                } else {
                                    hit
                                };
                                match chat_menu(
                                    &hit,
                                    profile_area,
                                    can_quote,
                                    can_view_profile,
                                    Some(different),
                                    language,
                                ) {
                                    Some(ChatMenuAction::Quote) => reply_to = Some(message.clone()),
                                    Some(ChatMenuAction::Copy) => {
                                        ui.ctx().copy_text(self.copy_message(translated))
                                    }
                                    Some(ChatMenuAction::CopyOriginal) => {
                                        ui.ctx().copy_text(self.copy_message(&message.text))
                                    }
                                    Some(ChatMenuAction::Profile) => {
                                        profile = Some(message.id.clone())
                                    }
                                    None => {}
                                }
                            }
                            if translate_enabled
                                && message.can_translate()
                                && translate_icon(
                                    ui,
                                    queued.binary_search(&message.id).is_ok(),
                                    language,
                                )
                                .clicked()
                            {
                                translate = Some(message.id.clone());
                            }
                        });
                    });
                    last_row = Some(row.response.rect);
                    let measured = row.response.rect.height();
                    if let Some(height) = row_layouts.get_mut(&message.id) {
                        *height = measured;
                    } else {
                        row_layouts.insert(message.id.clone(), measured);
                    }
                }
                if skipped != 0 {
                    last_row = Some(reserve_rows(ui, width, skipped, reserved));
                }
                if let Some(row) = last_row {
                    if jump {
                        ui.scroll_to_rect(row, Some(Align::BOTTOM));
                    }
                    let visible = ui.clip_rect();
                    latest_visible =
                        row.bottom() >= visible.top() && row.bottom() <= visible.bottom() + 2.0;
                }
                viewport.top()
            });
        self.row_layouts = layouts;
        // stick_to_bottom adjusts the offset after measuring the visible rows.
        if (output.inner - output.state.offset.y).abs() > 0.5 {
            ui.request_repaint();
        }
        let at_bottom =
            output.state.offset.y + output.inner_rect.height() + 1.0 >= output.content_size.y;
        if jump
            || (at_bottom
                && (follow
                    || (scroll_down || dragging)
                        && pointer.is_some_and(|point| output.inner_rect.contains(point))))
        {
            self.reading_history.remove(&self.chat);
        } else if !at_bottom {
            self.reading_history.insert(self.chat.clone());
        }
        if waiting && (jump || latest_visible && !self.reading_history.contains(&self.chat)) {
            self.unread.remove(&self.chat);
            ui.request_repaint();
        }
        if let Some(id) = profile {
            let key = self.chat.clone();
            self.open_player_profile(&key, Some(&id));
        }
        if let Some(message) = reply_to {
            self.quote_drafts.insert(self.chat.clone(), message);
            self.focus_entry = true;
            ui.request_repaint();
        }
        if let Some(id) = translate {
            self.translate_messages(vec![id]);
        }
    }

    fn tab_bar(&mut self, ui: &mut Ui, height: f32, side: TabSide, panel: Rect) {
        let language = self.settings.language;
        let mut selected = None;
        let mut closed = None;
        let mut profile = None;
        let time = ui.input(|input| input.time) as f32;
        let pulse = 0.5 - 0.5 * (time * std::f32::consts::TAU / 1.65).cos();
        let visible = self
            .tabs
            .iter()
            .filter(|tab| !self.closed_tabs.contains(&tab.key));
        if !self.hidden
            && visible
                .clone()
                .any(|tab| tab.live || self.pulses_for_unread(tab))
        {
            let delay = if ui.input(|i| i.focused) { 66 } else { 132 };
            ui.ctx().request_repaint_after(Duration::from_millis(delay));
        }
        ScrollArea::vertical()
            .id_salt("chat_tabs")
            .auto_shrink([false, true])
            .max_height(height)
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = TAB_SPACING;
                let width = ui.available_width();
                for tab in visible {
                    let current = tab.key == self.chat;
                    let active = tab.key == self.active_chat;
                    let unread = self.unread.get(&tab.key).map_or(0, HashSet::len);
                    let (rect, _) = ui.allocate_exact_size(vec2(width, TAB_HEIGHT), Sense::hover());
                    let mut select_rect = rect;
                    let mut right = rect.right() - 9.0;
                    let painter = ui.painter();
                    let close = if tab.local {
                        None
                    } else {
                        let hit = Rect::from_center_size(
                            pos2(rect.right() - 14.0, rect.center().y),
                            vec2(20.0, TAB_HEIGHT - 4.0),
                        );
                        select_rect.max.x = hit.left();
                        right = hit.left() - 2.0;
                        Some(ui.interact(hit, ui.id().with((&tab.key, "close")), Sense::click()))
                    };
                    let select = ui.interact(
                        select_rect,
                        ui.id().with((&tab.key, "select")),
                        Sense::click(),
                    );
                    let flash = self.pulses_for_unread(tab);
                    let hovered = ui.rect_contains_pointer(rect);
                    let fill = if flash {
                        Color32::from_rgba_unmultiplied(55, 37, 46, 247)
                            .lerp_to_gamma(Color32::from_rgb(107, 66, 52), 0.25 + 0.58 * pulse)
                    } else if current {
                        Color32::from_rgba_unmultiplied(85, 54, 80, 246)
                    } else if tab.live {
                        Color32::from_rgba_unmultiplied(32, 54, 53, 242)
                    } else if hovered {
                        Color32::from_rgba_unmultiplied(67, 50, 75, 240)
                    } else {
                        Color32::from_rgba_unmultiplied(43, 33, 54, 230)
                    };
                    let corners = match side {
                        TabSide::Right => CornerRadius {
                            nw: 4,
                            sw: 4,
                            ne: 9,
                            se: 9,
                        },
                        TabSide::Left => CornerRadius {
                            nw: 9,
                            sw: 9,
                            ne: 4,
                            se: 4,
                        },
                    };
                    painter.rect(
                        rect,
                        corners,
                        fill,
                        Stroke::new(
                            1.0_f32,
                            if flash {
                                BORDER.lerp_to_gamma(AMBER, 0.35 + 0.65 * pulse)
                            } else if tab.live {
                                BORDER.lerp_to_gamma(MINT, if current { 0.5 } else { 0.3 })
                            } else if current {
                                Color32::from_rgb(157, 105, 145)
                            } else {
                                BORDER
                            },
                        ),
                        StrokeKind::Inside,
                    );
                    if current {
                        let x = if side == TabSide::Right {
                            rect.left() + 2.5
                        } else {
                            rect.right() - 2.5
                        };
                        painter.line_segment(
                            [pos2(x, rect.top() + 8.0), pos2(x, rect.bottom() - 8.0)],
                            Stroke::new(
                                2.0_f32,
                                if flash {
                                    AMBER
                                } else if tab.live {
                                    MINT
                                } else {
                                    PINK
                                },
                            ),
                        );
                    }
                    if let Some(close) = close {
                        let ink = if close.hovered() && !self.busy {
                            INK
                        } else {
                            MUTED
                        };
                        if close.hovered() && !self.busy {
                            painter.rect_filled(
                                close.rect.shrink(2.0),
                                5,
                                Color32::from_rgb(99, 68, 96),
                            );
                        }
                        let center = close.rect.center();
                        for y in [-3.0, 3.0] {
                            painter.line_segment(
                                [center + vec2(-3.0, y), center + vec2(3.0, -y)],
                                Stroke::new(1.25_f32, ink),
                            );
                        }
                        if close
                            .on_hover_text(format!(
                                "{} · {}",
                                language.text("Fermer l’onglet"),
                                tab.name
                            ))
                            .clicked()
                            && !self.busy
                        {
                            closed = Some(tab.key.clone());
                        }
                    }
                    if unread > 0 {
                        let number = if unread > 99 {
                            "99+".into()
                        } else {
                            unread.to_string()
                        };
                        let badge_width = if unread > 9 { 22.0 } else { 16.0 };
                        let badge = Rect::from_center_size(
                            pos2(right - badge_width / 2.0, rect.center().y),
                            vec2(badge_width, 16.0),
                        );
                        painter.rect_filled(badge, 6, AMBER);
                        painter.text(
                            badge.center(),
                            Align2::CENTER_CENTER,
                            number,
                            FontId::proportional(10.0),
                            Color32::from_rgb(52, 33, 39),
                        );
                        right -= badge_width + 7.0;
                    }
                    if tab.live {
                        live_pulse(painter, pos2(right - 5.0, rect.center().y), pulse);
                        right -= 16.0;
                    } else if active {
                        painter.circle_filled(pos2(right - 3.0, rect.center().y), 2.5, MINT);
                        right -= 11.0;
                    }
                    let mut left = rect.left() + 10.0;
                    if tab.local {
                        let icon = Rect::from_center_size(
                            pos2(left + 6.0, rect.center().y - 1.0),
                            vec2(11.0, 9.0),
                        );
                        painter.rect_stroke(
                            icon,
                            2,
                            Stroke::new(1.0_f32, if current { PINK } else { MUTED }),
                            StrokeKind::Inside,
                        );
                        painter.line_segment(
                            [
                                icon.left_bottom() + vec2(3.0, -0.5),
                                icon.left_bottom() + vec2(5.5, 2.0),
                            ],
                            Stroke::new(1.0_f32, if current { PINK } else { MUTED }),
                        );
                        left += 18.0;
                    }
                    let format = TextFormat::simple(
                        FontId::proportional(13.0),
                        if current || unread > 0 { INK } else { MUTED },
                    );
                    let name = if tab.local {
                        language.text("Local")
                    } else {
                        &tab.name
                    };
                    let mut job = text::LayoutJob::single_section(name.to_owned(), format);
                    job.wrap = text::TextWrapping {
                        max_width: (right - left).max(16.0),
                        max_rows: 1,
                        break_anywhere: true,
                        ..Default::default()
                    };
                    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
                    painter.galley(
                        pos2(left, rect.center().y - galley.size().y / 2.0),
                        galley,
                        INK,
                    );
                    let mut tip = name.to_owned();
                    if active {
                        tip.push_str(" · ");
                        tip.push_str(language.text("Actif dans le jeu"));
                    }
                    if tab.live {
                        tip.push_str(" · ");
                        tip.push_str(language.text("Live activé"));
                    }
                    if unread > 0 {
                        use std::fmt::Write as _;
                        let _ = write!(tip, " · {unread} {}", language.text("Non lus"));
                    }
                    if !tab.live_error.is_empty() {
                        tip.push('\n');
                        tip.push_str(&language.message(&tab.live_error));
                    }
                    if !self.busy && select.clicked() {
                        selected = Some(tab.key.clone());
                    }
                    if !self.busy
                        && !tab.local
                        && chat_menu(&select, panel, false, true, None, language).is_some()
                    {
                        profile = Some(tab.key.clone());
                    }
                    select.on_hover_text(tip);
                }
            });
        if let Some(key) = closed {
            self.close_chat(key);
        } else if let Some(key) = selected {
            self.select_chat(key);
            self.focus_entry = true;
            ui.request_repaint();
        }
        if let Some(key) = profile {
            self.open_player_profile(&key, None);
        }
    }
}

impl eframe::App for Panel {
    fn clear_color(&self, _visuals: &Visuals) -> [f32; 4] {
        [0.0; 4]
    }

    fn persist_egui_memory(&self) -> bool {
        false
    }

    fn auto_save_interval(&self) -> Duration {
        Duration::from_secs(2)
    }

    fn save(&mut self, storage: &mut dyn eframe::Storage) {
        // eframe writes the current native bounds before calling this hook.
        // A minimized Windows viewport can report the taskbar position.
        if unsafe { IsIconic(self.hwnd) } != 0 {
            storage.set_string("window", self.saved_window.clone().unwrap_or_default());
        } else {
            self.saved_window = storage.get_string("window");
        }
    }

    fn logic(&mut self, ctx: &Context, _frame: &mut eframe::Frame) {
        self.tick(ctx);
    }

    fn ui(&mut self, ui: &mut Ui, _: &mut eframe::Frame) {
        self.draw(ui);
    }
}

impl Panel {
    fn tick(&mut self, ctx: &Context) {
        // The taskbar can restore the overlay without the Ctrl+Alt+R event.
        if self.hidden && unsafe { IsIconic(self.hwnd) == 0 && GetForegroundWindow() == self.hwnd }
        {
            self.hidden = false;
            self.focus_entry = true;
        }
        let started = Instant::now();
        while let Some(event) = self.bridge.as_ref().and_then(|b| b.events.try_recv().ok()) {
            self.event(ctx, event);
            if started.elapsed() >= Duration::from_millis(3) {
                ctx.request_repaint();
                break;
            }
        }
        self.advance_handoff(ctx);
        if self.bridge.is_some()
            && !self.updates.pending()
            && self
                .last_update_check
                .is_none_or(|last| last.elapsed() >= Duration::from_secs(3600))
        {
            self.check_updates();
        }
        if let Some(last) = self.last_update_check {
            let until_check = Duration::from_secs(3600).saturating_sub(last.elapsed());
            if !until_check.is_zero() {
                ctx.request_repaint_after(until_check);
            }
        }
    }

    fn draw(&mut self, ui: &mut Ui) {
        let language = self.settings.language;
        let ctx = ui.ctx().clone();
        if ctx.input(|i| i.key_pressed(Key::Escape)) && !self.busy && !Popup::is_any_open(&ctx) {
            if self.settings_form.is_some() && !self.saving_settings {
                self.close_settings();
            } else if self.settings_form.is_none() {
                self.hide();
            }
            return;
        }
        if self.settings_form.is_some() {
            if !self.hidden {
                self.wheel
                    .set_target(self.hwnd, self.game, ui.max_rect(), ctx.pixels_per_point());
            }
            resize::set_window_region(ui, self.hwnd, ui.max_rect(), None);
            self.settings_view(ui);
            resize::grip(ui, self.hwnd, ui.max_rect(), MUTED);
            return;
        }
        let tab_count = self
            .tabs
            .iter()
            .filter(|tab| !self.closed_tabs.contains(&tab.key))
            .count();
        let show_tabs = tab_count > 0;
        let side = self.settings.tabs_side;
        let rail = if show_tabs { TAB_WIDTH + TAB_GAP } else { 0.0 };
        let start = ui.cursor().min;
        let width = ui.available_width() - rail;
        let height = ui.available_height();
        let appearance = self.settings.appearance.clone();
        let panel_color = rgb(appearance.panel);
        let panel_ink = appearance.ink();
        let panel_muted = panel_color.lerp_to_gamma(panel_ink, 0.74);
        let accent = rgb(appearance.accent);
        let composer_surface = panel_color.lerp_to_gamma(panel_ink, 0.085);
        let content_origin = start + vec2(if side == TabSide::Left { rail } else { 0.0 }, 0.0);
        let content_rect = Rect::from_min_size(content_origin, vec2(width, height));
        let rail_rect = show_tabs.then(|| {
            let x = if side == TabSide::Left {
                0.0
            } else {
                width + TAB_GAP
            };
            let rows = tab_count as f32 * (TAB_HEIGHT + TAB_SPACING) - TAB_SPACING;
            let tab_height = rows.min((height - TAB_TOP - 4.0).max(0.0));
            Rect::from_min_size(start + vec2(x, TAB_TOP), vec2(TAB_WIDTH, tab_height))
        });
        resize::set_window_region(ui, self.hwnd, content_rect, rail_rect);
        if !self.hidden {
            // The native window region excludes the empty area below the tabs.
            // Route the wheel over the tab list as well as over the messages.
            self.wheel
                .set_target(self.hwnd, self.game, ui.max_rect(), ctx.pixels_per_point());
        }
        let mut content = ui.new_child(
            UiBuilder::new()
                .id_salt("private_panel")
                .max_rect(content_rect),
        );
        let f = Frame::new()
            .fill(appearance.background())
            .stroke(Stroke::new(
                1.0_f32,
                panel_color.lerp_to_gamma(panel_ink, 0.28),
            ))
            .corner_radius(14)
            .inner_margin(Margin::same(PADDING));
        f.show(&mut content, |ui| {
            ui.set_min_size(vec2(width, height) - Vec2::splat(2.0 * (f32::from(PADDING) + 1.0)));
            let title_height = 26.0;
            ui.horizontal(|ui| {
                let (mark, _) = ui.allocate_exact_size(vec2(24.0, title_height), Sense::hover());
                let p = ui.painter();
                p.circle_filled(mark.center(), 11.0, accent);
                let mark_ink = text_on(accent);
                let c = mark.center();
                for (y, direction) in [(-2.7, 1.0), (2.7, -1.0)] {
                    p.line_segment(
                        [c + vec2(-5.0, y), c + vec2(5.0, y)],
                        Stroke::new(1.2_f32, mark_ink),
                    );
                    p.line_segment(
                        [
                            c + vec2(5.0 * direction, y),
                            c + vec2(2.0 * direction, y - 2.6 * direction),
                        ],
                        Stroke::new(1.2_f32, mark_ink),
                    );
                }
                let name = if self.local {
                    language.text("Local")
                } else if self.name.is_empty() {
                    language.text("Messages privés")
                } else {
                    self.name.as_str()
                };
                let (label, _) = ui.allocate_exact_size(
                    vec2((ui.available_width() - 174.0).max(50.0), title_height),
                    Sense::hover(),
                );
                let mut title_style = TextFormat::simple(FontId::proportional(15.0), panel_ink);
                title_style.valign = Align::Center;
                let mut name_job = text::LayoutJob::single_section(name.to_owned(), title_style);
                name_job.wrap = text::TextWrapping {
                    max_width: label.width(),
                    max_rows: 1,
                    break_anywhere: true,
                    ..Default::default()
                };
                let name_galley = ui.fonts_mut(|fonts| fonts.layout_job(name_job));
                ui.painter().galley(
                    pos2(label.left(), label.center().y - name_galley.size().y / 2.0),
                    name_galley,
                    panel_ink,
                );
                if ui
                    .interact(label, Id::new("drag_panel"), Sense::drag())
                    .drag_started()
                {
                    ctx.send_viewport_cmd(ViewportCommand::StartDrag);
                }
                let live_fill = if self.live {
                    Color32::from_rgb(37, 71, 66)
                } else {
                    Color32::TRANSPARENT
                };
                let live_ink = if self.live { MINT } else { panel_muted };
                let live_tip = if self.live {
                    language.text("Désactiver la traduction automatique de cet onglet")
                } else {
                    language.text("Activer la traduction automatique de cet onglet")
                };
                if ui
                    .add_enabled_ui(!self.busy && (self.live || self.chat_available() && language != self.partner_language()), |ui| {
                        button(ui, language.text("Live"), live_tip, [74.0, 25.0], live_fill, live_ink)
                    })
                    .inner
                    .clicked()
                {
                    self.send(json!({"action": "live", "key": self.chat, "enabled": !self.live}));
                }
                let update_available = self.updates.available();
                if button(
                    ui,
                    if update_available { "↑" } else { "···" },
                    if update_available {
                        language.text("Mise à jour de 3dxtrad disponible")
                    } else {
                        language.text("Paramètres")
                    },
                    [24.0, 26.0],
                    Color32::TRANSPARENT,
                    if update_available { MINT } else { panel_muted },
                )
                .clicked()
                    && !self.busy
                    && !self.saving_settings
                {
                    self.show_settings();
                    if update_available {
                        self.settings_page = reglages::Page::Updates;
                    }
                }
                if button(
                    ui,
                    "−",
                    language.text("Réduire · Ctrl+Alt+R pour rouvrir"),
                    [24.0, 26.0],
                    Color32::TRANSPARENT,
                    panel_muted,
                )
                .clicked()
                {
                    self.hide();
                }
                if button(
                    ui,
                    "×",
                    language.text("Fermer"),
                    [23.0, 26.0],
                    Color32::TRANSPARENT,
                    panel_muted,
                )
                .clicked()
                {
                    ctx.send_viewport_cmd(ViewportCommand::Close);
                }
            });
            ui.add_space(7.0);
            if !self.chat.is_empty() {
                let in_game = self.chat == self.active_chat;
                let mut partner = self.partner_language();
                ui.horizontal(|ui| {
                    ui.label(RichText::new(language.text("Langue du chat")).size(10.5).color(panel_muted));
                    ui.add_enabled_ui(!self.busy, |ui| {
                        langue::select(ui, "chat_language", &mut partner, 112.0);
                    });
                    if partner != self.partner_language() {
                        self.send(json!({"action": "partner_language", "key": self.chat, "language": partner}));
                    }
                });
                ui.horizontal(|ui| {
                    let state = if !self.chat_available() {
                        "Local indisponible ici"
                    } else if in_game {
                        "Actif dans le jeu"
                    } else {
                        "En arrière-plan"
                    };
                    if self.tabs.len() > 1 || !in_game {
                        ui.add(Label::new(RichText::new(language.text(state)).size(10.5).color(panel_muted)).truncate());
                    }
                    let queued = self.translation_queue();
                    let is_remaining = |message: &Message| {
                        partner != language && message.can_translate() && queued.binary_search(&message.id).is_err()
                    };
                    let remaining = self.messages().iter().any(is_remaining);
                    let label = if !remaining && !queued.is_empty() {
                        format!("{} · {}", language.text("Traduction"), queued.len())
                    } else {
                        language.text("Tout traduire").into()
                    };
                    let tooltip = language.text("Traduire les messages restants");
                    let translate_all = ui
                        .with_layout(Layout::right_to_left(Align::Center), |ui| {
                            ui.add_enabled(
                                remaining,
                                Button::new(RichText::new(label).size(12.0).color(text_on(accent)))
                                    .fill(accent)
                                    .corner_radius(8),
                            )
                            .on_hover_text(tooltip)
                            .clicked()
                        })
                        .inner;
                    if translate_all {
                        let ids = self
                            .messages()
                            .iter()
                            .filter(|message| is_remaining(message))
                            .map(|message| message.id.clone())
                            .collect();
                        self.translate_messages(ids);
                    }
                });
            }
            let bottom = ui.max_rect().bottom();
            let composer_rect = Rect::from_min_max(
                pos2(ui.cursor().left(), bottom - saisie::HEIGHT),
                pos2(ui.max_rect().right(), bottom),
            );
            let footer_floor = composer_rect.top() - 8.0;
            let thread_top = ui.cursor().top();
            let footer_id = ui.make_persistent_id("composer_extras_height");
            let previous_height = ui
                .ctx()
                .data(|data| data.get_temp::<f32>(footer_id))
                .unwrap_or(0.0);
            let extras_rect = Rect::from_min_max(
                pos2(
                    composer_rect.left(),
                    (footer_floor - previous_height).max(thread_top + 32.0),
                ),
                pos2(composer_rect.right(), footer_floor),
            );
            let mut lower = ui.new_child(
                UiBuilder::new()
                    .id_salt("composer_extras")
                    .max_rect(extras_rect),
            );
            let draft_mismatch = !self.draft.trim().is_empty()
                && !self.chat.is_empty()
                && self.draft_chat != self.chat;
            let footer = lower
                .scope(|ui| {
                    if let Some(quote) = self.quote_drafts.get(&self.chat) {
                        let text = quote.translation.as_ref().unwrap_or(&quote.text);
                        let mut cancel = false;
                        ui.horizontal(|ui| {
                            let width = (ui.available_width() - 33.0).max(0.0);
                            ui.allocate_ui_with_layout(
                                vec2(width, 0.0),
                                Layout::top_down(Align::Min),
                                |ui| {
                                    self.message_quote(
                                        ui,
                                        &quote.author,
                                        &quote.time,
                                        text,
                                        composer_surface,
                                        panel_ink,
                                    );
                                },
                            );
                            cancel = ui
                                .add_enabled(
                                    !self.busy,
                                    Button::new("×").min_size(vec2(24.0, 24.0)),
                                )
                                .on_hover_text(language.text("Retirer la citation"))
                                .clicked();
                        });
                        if cancel {
                            self.quote_drafts.remove(&self.chat);
                            self.focus_entry = true;
                        }
                    }
                    if !self.chat.is_empty() {
                        let error = if self.live_blocked.is_empty() {
                            self.tabs
                                .iter()
                                .find(|tab| tab.key == self.chat)
                                .map(|tab| tab.live_error.as_str())
                                .unwrap_or_default()
                        } else {
                            self.live_blocked.as_str()
                        };
                        if !error.is_empty() {
                            ui.add(Label::new(RichText::new(self.settings.game.message(language,error)).size(11.5).color(PINK)).wrap());
                            if ui.small_button(language.text("Réessayer la traduction")).clicked() {
                                self.send(json!({"action": "retry_live", "key": self.chat}));
                            }
                        }
                    }
                    if !self.busy && !self.notice.is_empty() {
                        ui.add(
                            Label::new(RichText::new(self.settings.game.message(language,&self.notice)).size(11.5).color(panel_muted))
                                .wrap(),
                        );
                    }
                    let composer_empty = self.draft.trim().is_empty()
                        && !self.quote_drafts.contains_key(&self.chat)
                        && self.emoji_drafts.get(&self.chat).is_none_or(Vec::is_empty);
                    if let Some(uncertain) = self.uncertain.get_mut(&self.chat)
                        && !uncertain.is_empty()
                    {
                        ui.horizontal_wrapped(|ui| {
                            ui.label(RichText::new(language.text("Envoi non confirmé")).size(11.5).color(AMBER));
                            if ui
                                .add_enabled(
                                    !self.busy && composer_empty,
                                    Button::new(language.text("Récupérer le texte")),
                                )
                                .on_hover_text(
                                    language.text("Vérifie le chat du jeu avant de renvoyer le message."),
                                )
                                .on_disabled_hover_text(
                                    language.text("Le texte reste disponible. Termine ton brouillon en cours."),
                                )
                                .clicked()
                                && let Some(draft) = uncertain.pop()
                            {
                                self.draft = draft.text;
                                self.draft_chat.clone_from(&self.chat);
                                self.emoji_drafts.insert(self.chat.clone(), draft.emojis);
                                if let Some(quote) = draft.quote {
                                    self.quote_drafts.insert(self.chat.clone(), quote);
                                }
                                self.focus_entry = true;
                            }
                        });
                    }
                    if draft_mismatch && self.notice.is_empty() {
                        ui.label(
                            RichText::new(language.text("Brouillon d’un autre MP."))
                                .size(11.5)
                                .color(panel_muted),
                        );
                    }
                    if self.emoji_open {
                        self.emoji_picker(ui);
                        ui.add_space(5.0);
                    }
                    if let Some(emojis) = self.emoji_drafts.get_mut(&self.chat) {
                        let mut remove = None;
                        ui.horizontal_wrapped(|ui| {
                            for (index, emoji) in emojis.iter().enumerate() {
                                let button = if let Some((id,uv))=self.atlas.as_ref().and_then(|a| a.lookup(&emoji.name)){
                                    Button::new((Image::new((id,Vec2::splat(19.0))).uv(uv), "×")).corner_radius(6)
                                } else {
                                    Button::new(format!("{} ×",emoji.caption())).small()
                                };
                                if ui
                                    .add_enabled(!self.busy, button)
                                    .on_hover_text(language.text("Retirer cet émoji"))
                                    .clicked()
                                {
                                    remove = Some(index);
                                }
                            }
                        });
                        if let Some(index) = remove {
                            emojis.remove(index);
                        }
                    }
                })
                .response;
            let actual_height = footer.rect.height();
            if (actual_height - previous_height).abs() > 0.5 {
                ui.ctx()
                    .data_mut(|data| data.insert_temp(footer_id, actual_height));
                ui.ctx().request_repaint();
            }
            let mut composer =
                ui.new_child(UiBuilder::new().id_salt("composer").max_rect(composer_rect));
            self.composer(&mut composer, composer_surface, accent, draft_mismatch);
            let footer_top = (footer_floor - previous_height).max(thread_top + 32.0);
            let badge_height = if self.unread.contains_key(&self.chat) {
                25.0
            } else {
                0.0
            };
            let thread_bottom = footer_top - badge_height - 4.0;
            let thread_height = (thread_bottom - thread_top).max(0.0);
            if self.messages().is_empty() {
                if self.chat_available() {
                    ui.label(
                        RichText::new(if self.local {
                            language.text("En attente des messages de la room")
                        } else {
                            language.text("Écris le premier message")
                        })
                        .size(12.0)
                        .color(panel_muted),
                    );
                }
            } else {
                self.conversation_thread(ui, thread_height);
                if let Some(unread) = self.unread.get(&self.chat) {
                    let label = format!("↓  {} {}", unread.len(), language.text("Non lus"));
                    let badge_rect = Rect::from_min_max(
                        pos2(composer_rect.left(), footer_top - badge_height),
                        pos2(composer_rect.right(), footer_top),
                    );
                    let mut badge = ui.new_child(
                        UiBuilder::new()
                            .id_salt("unread_badge")
                            .max_rect(badge_rect)
                            .layout(Layout::right_to_left(Align::Center)),
                    );
                    if badge
                        .small_button(RichText::new(label).color(AMBER))
                        .on_hover_text(language.text("Aller au dernier message"))
                        .clicked()
                    {
                        self.jump_to_latest = true;
                        ui.request_repaint();
                    }
                }
            }
        });
        if let Some(rail_rect) = rail_rect {
            let mut tabs = ui.new_child(UiBuilder::new().id_salt("sidebar").max_rect(rail_rect));
            self.tab_bar(&mut tabs, rail_rect.height(), side, content_rect);
        }
        resize::grip(ui, self.hwnd, content_rect, panel_muted);
        if self.handoff.is_some() {
            ctx.request_repaint_after(Duration::from_millis(15));
        }
    }
}

fn folder() -> PathBuf {
    let exe = std::env::current_exe().expect("executable path");
    exe.ancestors()
        .skip(1)
        .find(|path| path.join("runtime/service.py").is_file() || path.join("service.py").is_file())
        .or_else(|| exe.parent())
        .expect("executable directory")
        .to_owned()
}

fn cleanup_update(path: PathBuf) {
    let Some(directory) = path.parent() else {
        return;
    };
    let Some(name) = directory.file_name().and_then(|name| name.to_str()) else {
        return;
    };
    let temp = std::env::temp_dir();
    if path
        .file_name()
        .is_none_or(|name| name != "3dxtrad-setup-x64.exe")
        || !name.starts_with("3dxtrad-update-")
        || directory.parent() != Some(temp.as_path())
    {
        return;
    }
    let directory = directory.to_owned();
    thread::spawn(move || {
        for _ in 0..15 {
            match std::fs::remove_file(&path) {
                Ok(()) => {
                    let _ = std::fs::remove_dir(&directory);
                    return;
                }
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => return,
                Err(_) => thread::sleep(Duration::from_secs(1)),
            }
        }
    });
}

fn main() -> eframe::Result {
    let mut args = std::env::args_os().skip(1);
    let demo = match args.next() {
        Some(flag) if flag == "--demo" => true,
        Some(flag) if flag == "--cleanup-update" => {
            if let Some(path) = args.next() {
                cleanup_update(PathBuf::from(path));
            }
            false
        }
        _ => false,
    };
    let folder = if demo { PathBuf::new() } else { folder() };
    let mut viewport = ViewportBuilder::default()
        .with_title(TITLE)
        .with_icon(
            eframe::icon_data::from_png_bytes(include_bytes!("../assets/3dxtrad.png"))
                .expect("embedded 3dxtrad icon"),
        )
        .with_inner_size(INITIAL_SIZE)
        .with_min_inner_size(MIN_SIZE)
        .with_max_inner_size(MAX_SIZE)
        .with_resizable(true)
        .with_decorations(false)
        .with_transparent(true)
        .with_always_on_top();
    unsafe {
        let mut rect = std::mem::zeroed();
        if GetWindowRect(GetForegroundWindow(), &mut rect) != 0 && rect.right - rect.left > 900 {
            viewport = viewport.with_position([
                (rect.right as f32 - INITIAL_SIZE.x - 32.0).max(0.0),
                (rect.top + 88) as f32,
            ]);
        }
    }
    let persistence_path = (!demo)
        .then(|| std::env::var_os("LOCALAPPDATA"))
        .flatten()
        .map(|path| PathBuf::from(path).join("RommIA/Traducteur 3DXChat/fenetre.ron"));
    if !std::env::args_os().any(|arg| arg == "--opengl") {
        if fenetre::run(viewport.clone(), &folder, demo, persistence_path.as_deref()).is_err() {
            // A second winit event loop can't be started in the same process.
            let mut fallback = Command::new(std::env::current_exe().expect("3dxtrad path"));
            if demo {
                fallback.arg("--demo");
            }
            // The launcher exits immediately. Windows closes the handle on drop.
            drop(fallback.arg("--opengl").spawn().expect("OpenGL fallback"));
        }
        return Ok(());
    }
    eframe::run_native(
        TITLE,
        eframe::NativeOptions {
            viewport,
            persist_window: !demo,
            persistence_path,
            ..Default::default()
        },
        Box::new(move |cc| Ok(Box::new(Panel::new(cc, &folder, demo)))),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wait_for_the_game_after_menu_close_and_never_steal_another_apps_focus() {
        let panel = 1 as HWND;
        let game = 2 as HWND;
        let other = 3 as HWND;
        let step = |hwnd, ms, n| focus_step(hwnd, panel, game, Duration::from_millis(ms), n);
        assert_eq!(step(panel, 0, 0), FocusStep::Wait);
        assert_eq!(step(panel, 31, 0), FocusStep::Activate);
        assert_eq!(step(std::ptr::null_mut(), 70, 1), FocusStep::Wait);
        assert_eq!(step(panel, 185, 1), FocusStep::Activate);
        assert_eq!(step(game, 212, 2), FocusStep::Ready);
        assert_eq!(step(panel, 700, 2), FocusStep::Cancel);
        assert_eq!(step(other, 80, 1), FocusStep::Cancel);
    }

    #[test]
    fn game_switch_keeps_drafts_and_quotes_separate_even_with_identical_chat_ids() {
        let ctx = Context::default();
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        panel.game = 1 as HWND;
        panel.draft = "first game".into();
        panel
            .quote_drafts
            .insert("demo".into(), panel.tabs[1].messages[0].clone());
        panel.event(
            &ctx,
            Event::Settings {
                saved: true,
                options: Settings {
                    game: Game::Match,
                    ..Default::default()
                },
            },
        );
        assert!(panel.tabs.is_empty() && panel.emojis.is_empty());
        panel.change_window(2);
        panel.select_chat("demo".into());
        assert!(panel.draft.is_empty() && panel.quote_drafts.is_empty());
        panel.draft = "other game".into();
        panel.event(
            &ctx,
            Event::Settings {
                saved: true,
                options: Settings::default(),
            },
        );
        panel.change_window(1);
        panel.select_chat("demo".into());
        assert_eq!(panel.draft, "first game");
        assert!(panel.quote_drafts.contains_key("demo"));
        assert_eq!(
            Game::Match.message(Language::En, "Connexion à 3DXChat…"),
            "Connecting to Match3D Reborn…"
        );
    }

    #[test]
    fn draft_and_quote_stay_with_their_private_chat() {
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        panel.draft = "sample".into();
        panel.draft_chat.clone_from(&panel.chat);
        panel
            .quote_drafts
            .insert(panel.chat.clone(), panel.messages()[0].clone());
        panel.select_chat("demo-2".into());
        assert!(panel.draft.is_empty());
        assert!(!panel.quote_drafts.contains_key(&panel.chat));
        panel.select_chat("demo".into());
        assert_eq!(panel.reply_source(), "sample");
        assert_eq!(panel.quote_drafts[&panel.chat].id, "0");
    }

    #[test]
    fn translated_delta_keeps_unread_count_and_scroll_state() {
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        panel.reading_history.insert("demo-2".into());
        let delta: ChatDelta = serde_json::from_value(json!({
            "key":"demo-2", "name":"Alex", "live":true,
            "messages":[{"id":"example","author":"Alex","time":"21:19","text":"Hi",
                         "incoming":true,"translation":"Salut"}]
        }))
        .unwrap();
        panel.tabs = panel.apply_chat_delta(vec!["demo-2".into()], vec![delta]);
        assert_eq!(panel.unread["demo-2"].len(), 1);
        assert!(panel.reading_history.contains("demo-2"));
        assert_eq!(panel.tabs[0].messages.len(), 1);
        assert_eq!(panel.tabs[0].messages[0].translation, Some("Salut".into()));
    }

    #[test]
    fn long_history_only_lays_out_visible_bubbles_and_follows_the_last_message() {
        let ctx = Context::default();
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        let mut message = panel.tabs[1].messages[0].clone();
        message.translation = None;
        panel.tabs[1].messages = (0..5000)
            .map(|i| {
                let mut row = message.clone();
                row.id = i.to_string();
                row.text = ChatText::Plain(format!("Line {i} {}", "hello ".repeat(i % 12)));
                row
            })
            .collect();
        let render = |panel: &mut Panel, width, target: &str| {
            let mut visible = false;
            for _ in 0..5 {
                let output = ctx.run_ui(RawInput::default(), |ui| {
                    ui.set_width(width);
                    panel.conversation_thread(ui, 410.0);
                });
                visible = output.shapes.iter().any(|clipped| {
                    matches!(&clipped.shape,
                    Shape::Text(label) if label.galley.text().starts_with(target))
                });
            }
            visible
        };
        assert!(render(&mut panel, 370.0, "Line 4999"));
        assert!(render(&mut panel, 240.0, "Line 4999"));
        assert!(panel.row_layouts["demo"].len() < 100);
        assert!(!panel.reading_history.contains("demo"));
        message.id = "latest".into();
        message.text = "Latest message".into();
        panel.tabs[1].messages.push(message);
        panel
            .unread
            .insert("demo".into(), HashSet::from(["latest".into()]));
        assert!(render(&mut panel, 240.0, "Latest message"));
        assert!(!panel.unread.contains_key("demo"));

        // Simulate scrolling back, then an incoming message. The unread
        // badge must survive until the reader chooses to jump to the end.
        let _ = ctx.run_ui(RawInput::default(), |ui| {
            let id = ui.make_persistent_id(Id::new((
                "conversation_thread",
                panel.settings.game,
                panel.game as isize,
                &panel.chat,
            )));
            let mut state = scroll_area::State::load(&ctx, id).unwrap();
            state.offset.y = 0.0;
            state.store(&ctx, id);
        });
        panel.reading_history.insert("demo".into());
        assert!(render(&mut panel, 240.0, "Line 0 "));
        let mut next = panel.tabs[1].messages.last().unwrap().clone();
        next.id = "new".into();
        next.text = "After scroll".into();
        panel.tabs[1].messages.push(next);
        panel
            .unread
            .insert("demo".into(), HashSet::from(["new".into()]));
        assert!(render(&mut panel, 240.0, "Line 0 "));
        assert!(panel.unread.contains_key("demo"));
        panel.jump_to_latest = true;
        assert!(render(&mut panel, 240.0, "After scroll"));
        assert!(!panel.unread.contains_key("demo"));
        assert!(!panel.reading_history.contains("demo"));
    }

    #[test]
    fn wrapped_emote_keeps_the_author_purple_and_the_list_green_in_the_chat() {
        let ctx = Context::default();
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        let names = "Luna, June, Kai, Star, Phoenix, Sky, One, Seven, Blue, Echo, Iris, Sol";
        let tab: ChatTab = serde_json::from_value(json!({
            "key":"room-local", "name":"Local", "local":true, "live":true,
            "messages":[
                {"id":"1","author":"Ari","time":"11:03","kind":"emote","incoming":true,
                 "text":[[null,"Roll order: "],["#33f098",names]],
                 "translation":[[null,"Ordre de lancer : "],["#33f098",names],[null," !"]]},
                {"id":"2","author":"Sol","time":"11:03","kind":"roll","incoming":true,
                 "text":"rolls out 1 of 12","translation":"obtient 1 sur 12"},
                {"id":"3","author":"Kai","time":"11:03","incoming":true,"text":"OK",
                 "quote":{"author":"Ari","time":"11:03","text":[["#33f098","Luna"]]}}
            ]
        }))
        .unwrap();
        panel.chat.clone_from(&tab.key);
        panel.tabs.push(tab);
        let output = ctx.run_ui(RawInput::default(), |ui| {
            ui.set_width(300.0);
            panel.conversation_thread(ui, 410.0);
        });
        let text = |prefix: &str| {
            output
                .shapes
                .iter()
                .find_map(|clipped| match &clipped.shape {
                    Shape::Text(label) if label.galley.text().starts_with(prefix) => {
                        Some(&label.galley)
                    }
                    _ => None,
                })
                .unwrap_or_else(|| panic!("missing bubble {prefix}"))
        };
        let emote = text("Ari Ordre");
        let green = Color32::from_rgb(0x33, 0xf0, 0x98);
        assert_eq!(emote.text(), format!("Ari Ordre de lancer : {names} !"));
        assert_eq!(emote.job.sections.first().unwrap().format.color, EMOTE_INK);
        assert_eq!(emote.job.sections.last().unwrap().format.color, EMOTE_INK);
        let green_rows = emote
            .rows
            .iter()
            .filter(|row| row.visuals.mesh.vertices.iter().any(|v| v.color == green))
            .count();
        assert!(green_rows >= 2);
        assert_eq!(text("Sol obtient").job.sections[0].format.color, ROLL_INK);
        let quote = &text("Luna").job.sections[0].format;
        assert!(quote.italics);
        assert_eq!(quote.color, green);
    }

    #[test]
    fn colored_emoji_and_unicode_share_the_same_visible_and_copied_text() {
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        let text: ChatText = serde_json::from_value(json!([
            ["#f00", "Привет"],
            [null, ", "],
            ["#33f098ff", "Élo<sprite name=\"winking-face_1F609\">"]
        ]))
        .unwrap();
        let job = panel
            .bubble_text(
                &text,
                "",
                TextFormat::simple(FontId::proportional(14.0), INK),
            )
            .job;
        assert_eq!(job.text, panel.copy_message(&text));
        assert_eq!(job.text, "Привет, Élo😉");
        assert_eq!(job.sections[0].format.color, Color32::RED);
        assert_eq!(job.sections[1].format.color, INK);
        assert_eq!(
            job.sections[2].format.color,
            Color32::from_rgb(0x33, 0xf0, 0x98)
        );
    }

    #[test]
    fn composer_accepts_enter_in_each_language_without_a_real_game() {
        let ctx = Context::default();
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        let render = |panel: &mut Panel, events| {
            let _ = ctx.run_ui(
                RawInput {
                    events,
                    ..Default::default()
                },
                |ui| {
                    panel.composer(ui, SURFACE, PINK, false);
                },
            );
        };
        for language in [
            Language::En,
            Language::Fr,
            Language::De,
            Language::Ru,
            Language::Es,
            Language::It,
        ] {
            panel.settings.language = language;
            panel.draft = "test".into();
            panel.draft_chat.clone_from(&panel.chat);
            panel.focus_entry = true;
            panel.notice.clear();
            render(&mut panel, vec![]);
            let enter = |pressed| eframe::egui::Event::Key {
                key: Key::Enter,
                physical_key: None,
                pressed,
                repeat: false,
                modifiers: Modifiers::NONE,
            };
            render(&mut panel, vec![enter(true), enter(false)]);
            // A missing bridge is how this test observes the request without dispatching it.
            assert_eq!(panel.notice, "Le moteur de traduction est indisponible.");
            assert_eq!(panel.draft, "test");
        }
    }
}
