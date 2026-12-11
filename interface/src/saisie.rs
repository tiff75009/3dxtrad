use eframe::egui::*;

use super::{Panel, text_on};

const ICON_SIZE: f32 = 34.0;
pub(super) const HEIGHT: f32 = 47.0;

pub(super) fn is_roll_command(text: &str) -> bool {
    let text = text.trim();
    let Some(prefix) = text.get(..5) else {
        return false;
    };
    let suffix = &text[5..];
    prefix.eq_ignore_ascii_case("/roll")
        && (suffix.eq_ignore_ascii_case("x") || suffix.bytes().all(|byte| byte.is_ascii_digit()))
}

enum Icon {
    Smile,
    Send,
}

fn icon_button(
    ui: &mut Ui,
    icon: Icon,
    tooltip: &str,
    enabled: bool,
    fill: Color32,
    ink: Color32,
) -> Response {
    ui.add_enabled_ui(enabled, |ui| {
        let (rect, response) = ui.allocate_exact_size(Vec2::splat(ICON_SIZE), Sense::click());
        response.widget_info(|| WidgetInfo::labeled(WidgetType::Button, enabled, tooltip));
        let p = ui.painter();
        let center = rect.center();
        p.circle_filled(
            center,
            ICON_SIZE / 2.0,
            if response.hovered() {
                fill.lerp_to_gamma(ink, 0.13)
            } else {
                fill
            },
        );
        if response.has_focus() {
            p.circle_stroke(center, ICON_SIZE / 2.0 - 0.6, Stroke::new(1.0_f32, ink));
        }
        let stroke = Stroke::new(1.6_f32, ink);
        match icon {
            Icon::Smile => {
                p.circle_stroke(center, 7.7, stroke);
                for x in [-2.7, 2.7] {
                    p.circle_filled(center + vec2(x, -2.0), 0.9, ink);
                }
                p.add(Shape::line(
                    [(-3.1, 1.5), (-1.9, 2.9), (0.0, 3.5), (1.9, 2.9), (3.1, 1.5)]
                        .map(|(x, y)| center + vec2(x, y))
                        .to_vec(),
                    stroke,
                ));
            }
            Icon::Send => {
                p.line_segment([center + vec2(0.0, 6.0), center + vec2(0.0, -6.0)], stroke);
                p.add(Shape::line(
                    [
                        center + vec2(-4.5, -1.5),
                        center + vec2(0.0, -6.0),
                        center + vec2(4.5, -1.5),
                    ]
                    .to_vec(),
                    stroke,
                ));
            }
        }
        response.on_hover_text(tooltip)
    })
    .inner
}

impl Panel {
    pub(super) fn composer(
        &mut self,
        ui: &mut Ui,
        surface: Color32,
        accent: Color32,
        draft_mismatch: bool,
    ) {
        let edit_id = Id::new("draft");
        let ink = text_on(surface);
        let soft = surface.lerp_to_gamma(ink, 0.67);
        let outlined = ui.memory(|memory| memory.has_focus(edit_id)) || self.focus_entry;
        Frame::new()
            .fill(surface)
            .stroke(Stroke::new(
                1.0_f32,
                if outlined {
                    surface.lerp_to_gamma(ink, 0.49)
                } else {
                    surface.lerp_to_gamma(ink, 0.21)
                },
            ))
            .corner_radius(22)
            .inner_margin(Margin {
                left: 5,
                right: 5,
                top: 5,
                bottom: 5,
            })
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 5.0;
                    let emoji = icon_button(
                        ui,
                        Icon::Smile,
                        "Émojis de 3DXChat",
                        !self.busy && !self.emojis.is_empty(),
                        if self.emoji_open {
                            surface.lerp_to_gamma(ink, 0.16)
                        } else {
                            surface
                        },
                        soft,
                    );
                    if emoji.clicked() {
                        self.emoji_open = !self.emoji_open;
                    }
                    let edit_space = (ui.available_width() - ICON_SIZE - 43.0).max(64.0);
                    let edit = ui.add_enabled(
                        !self.busy,
                        TextEdit::singleline(&mut self.draft)
                            .id(edit_id)
                            .desired_width(edit_space)
                            .desired_rows(1)
                            .min_size(vec2(edit_space, ICON_SIZE))
                            .hint_text(
                                RichText::new(if self.local {
                                    "Écrire dans le Local…"
                                } else {
                                    "Écrire en français…"
                                })
                                .color(soft),
                            )
                            .text_color(ink)
                            .font(FontId::proportional(14.0))
                            .vertical_align(Align::Center)
                            .margin(Margin::ZERO)
                            .frame(Frame::NONE),
                    );
                    if self.focus_entry && !self.busy {
                        edit.request_focus();
                        self.focus_entry = false;
                    }
                    if edit.changed() {
                        if self.draft.trim().is_empty() {
                            self.draft_chat.clear();
                        } else if self.draft_chat.is_empty() {
                            self.draft_chat.clone_from(&self.chat);
                        }
                    }
                    let has_emojis = self
                        .emoji_drafts
                        .get(&self.chat)
                        .is_some_and(|emojis| !emojis.is_empty());
                    let ready = !self.busy && (!self.draft.trim().is_empty() || has_emojis);
                    let can_send = ready && !self.chat.is_empty() && !draft_mismatch;
                    let roll = is_roll_command(&self.draft);
                    let preview = ui
                        .add_enabled(
                            ready && !roll,
                            Button::new(RichText::new("EN").size(11.0).strong().color(soft))
                                .fill(surface.lerp_to_gamma(ink, 0.075))
                                .corner_radius(8)
                                .min_size(vec2(31.0, 27.0)),
                        )
                        .on_disabled_hover_text("Les lancers sont envoyés directement au jeu")
                        .on_hover_text("Aperçu anglais · Maj+Entrée")
                        .clicked();
                    let send = icon_button(
                        ui,
                        Icon::Send,
                        if roll {
                            "Lancer les dés · Entrée"
                        } else {
                            "Traduire et envoyer · Entrée"
                        },
                        can_send,
                        if can_send {
                            accent
                        } else {
                            surface.lerp_to_gamma(ink, 0.14)
                        },
                        if can_send { text_on(accent) } else { soft },
                    )
                    .clicked();
                    let enter = (edit.has_focus() || edit.lost_focus())
                        && ui.input(|input| input.key_pressed(Key::Enter));
                    let shift = ui.input(|input| input.modifiers.shift);
                    if (preview || enter && shift) && ready && !roll {
                        self.reply(true);
                    } else if (send || enter && !shift) && can_send {
                        self.reply(false);
                    }
                });
            });
    }
}
