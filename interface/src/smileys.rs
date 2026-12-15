//! Inline pictures use the text engine's own wrapping and truncation.
use super::{ChatText, Panel};
use eframe::egui::*;

struct Icon {
    character: usize,
    texture: TextureId,
    uv: Rect,
    side: f32,
}

#[derive(Default)]
pub(super) struct BubbleText {
    pub job: text::LayoutJob,
    icons: Vec<Icon>,
}

impl Panel {
    pub(super) fn bubble_text(
        &self,
        text: &ChatText,
        author: &str,
        style: TextFormat,
    ) -> BubbleText {
        self.layout_message(text, author, style, true)
    }

    pub(super) fn copy_message(&self, text: &ChatText) -> String {
        self.layout_message(text, "", TextFormat::default(), false)
            .job
            .text
    }

    fn layout_message(
        &self,
        text: &ChatText,
        author: &str,
        style: TextFormat,
        pictures: bool,
    ) -> BubbleText {
        let mut layout = BubbleText::default();
        if !author.is_empty() {
            layout.job.append(&format!("{author} "), 0.0, style.clone());
        }
        let atlas = if pictures { self.atlas.as_ref() } else { None };
        let mut counted = 0;
        let mut character = 0;
        let mut append = |mut value: &str, format: TextFormat| {
            const TAG: &str = "<sprite name=\"";
            while let Some((before, tag)) = value.split_once(TAG) {
                let Some((name, after)) = tag.split_once("\">") else {
                    break;
                };
                if name.is_empty()
                    || name.len() > 120
                    || !name
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_'))
                {
                    break;
                }
                if !before.is_empty() {
                    layout.job.append(before, 0., format.clone());
                }
                if let Some((texture, uv)) = atlas.and_then(|a| a.lookup(name)) {
                    character += layout.job.text[counted..].chars().count();
                    counted = layout.job.text.len();
                    let side = (format.font_id.size * 1.45).round();
                    layout.icons.push(Icon {
                        character,
                        texture,
                        uv,
                        side,
                    });
                    // A transparent wide glyph reserves a non-breaking cell.
                    // Track its character index so real letters are untouched.
                    let mut cell =
                        TextFormat::simple(FontId::proportional(side * 1.25), Color32::TRANSPARENT);
                    cell.line_height = Some(side + 2.);
                    layout.job.append("M", 0., cell);
                } else if let Some(emoji) = self
                    .emojis
                    .iter()
                    .find(|e| e.name == name && !e.glyph.is_empty())
                {
                    layout.job.append(&emoji.glyph, 0., format.clone());
                } else {
                    layout.job.append(&format!("‹{name}›"), 0., format.clone());
                }
                value = after;
            }
            if !value.is_empty() {
                layout.job.append(value, 0., format);
            }
        };
        match text {
            ChatText::Plain(value) => append(value, style),
            ChatText::Runs(runs) => {
                for (hex, value) in runs {
                    let mut run = style.clone();
                    if let Some(color) = hex.as_deref().and_then(|s| Color32::from_hex(s).ok()) {
                        run.color = color;
                    }
                    append(value, run);
                }
            }
        }
        layout
    }
}

impl BubbleText {
    pub fn show(self, ui: &mut Ui, truncate: bool) {
        let label = Label::new(self.job);
        let label = if truncate {
            label.truncate()
        } else {
            label.wrap()
        };
        if self.icons.is_empty() {
            ui.add(label);
            return;
        }
        let (origin, galley, response) = label.selectable(false).layout_in_ui(ui);
        if !ui.is_rect_visible(response.rect) {
            return;
        }
        ui.painter()
            .galley(origin, galley.clone(), ui.visuals().text_color());
        let mut start = 0;
        let mut icons = self.icons.iter().peekable();
        for row in &galley.rows {
            let end = start + row.glyphs.len();
            while let Some(icon) = icons.next_if(|i| i.character < end) {
                let Some(g) = row.glyphs.get(icon.character.saturating_sub(start)) else {
                    continue;
                };
                if g.chr != 'M' || icon.character < start {
                    continue;
                }
                let center = origin
                    + row.pos.to_vec2()
                    + vec2(g.pos.x + g.advance_width * 0.5, row.size.y * 0.5);
                let rect =
                    Rect::from_center_size(center, Vec2::splat(icon.side.min(g.advance_width)));
                ui.painter()
                    .image(icon.texture, rect, icon.uv, Color32::WHITE);
            }
            start = end + usize::from(row.ends_with_newline);
        }
    }
}
