use eframe::egui::*;
use serde_json::json;

use super::{
    Appearance, BORDER, Game, INK, Language, MUTED, OPENAI_MODELS, PINK, Panel, ReplyTone, TabSide,
    UpdateResult, UpdateState, VERSION, langue, rgb, text_on,
};

const CARD: Color32 = Color32::from_rgb(44, 34, 51);
const FIELD: Color32 = Color32::from_rgb(32, 24, 39);
const ACTIVE: Color32 = Color32::from_rgb(80, 52, 77);
const ACCENT: Color32 = Color32::from_rgb(144, 96, 137);
const DIVIDER: Color32 = Color32::from_rgb(71, 55, 80);

#[derive(Default, PartialEq, Eq)]
pub(super) enum Page {
    #[default]
    Interface,
    Appearance,
    Translation,
    Updates,
}

fn action(ui: &mut Ui, label: &str, width: f32, primary: bool) -> Response {
    ui.add_sized(
        [width, 33.0],
        Button::new(RichText::new(label).size(12.5).strong().color(if primary {
            FIELD
        } else {
            INK
        }))
        .fill(if primary { PINK } else { CARD })
        .stroke(if primary {
            Stroke::NONE
        } else {
            Stroke::new(1.0_f32, DIVIDER)
        })
        .corner_radius(9),
    )
}

fn segments<T: PartialEq, const N: usize>(ui: &mut Ui, value: &mut T, choices: [(&str, T); N]) {
    Frame::new()
        .fill(FIELD)
        .stroke(Stroke::new(1.0_f32, DIVIDER))
        .corner_radius(11)
        .inner_margin(3)
        .show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 3.0;
                let width = (ui.available_width() - 3.0 * (N - 1) as f32) / N as f32;
                for (label, choice) in choices {
                    let selected = *value == choice;
                    let button =
                        Button::new(RichText::new(label).size(12.5).strong().color(if selected {
                            INK
                        } else {
                            MUTED
                        }))
                        .fill(if selected { ACTIVE } else { FIELD })
                        .stroke(if selected {
                            Stroke::new(1.0_f32, ACCENT)
                        } else {
                            Stroke::NONE
                        })
                        .corner_radius(7);
                    let response = ui.add_sized([width, 29.0], button);
                    response.widget_info(|| {
                        WidgetInfo::selected(
                            WidgetType::SelectableLabel,
                            ui.is_enabled(),
                            selected,
                            label,
                        )
                    });
                    if response.clicked() {
                        *value = choice;
                    }
                }
            });
        });
}

fn card(ui: &mut Ui, contents: impl FnOnce(&mut Ui)) {
    Frame::new()
        .fill(CARD)
        .stroke(Stroke::new(1.0_f32, DIVIDER))
        .corner_radius(12)
        .inner_margin(11)
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.spacing_mut().item_spacing.y = 5.0;
            contents(ui);
        });
}

fn heading(ui: &mut Ui, text: &str) {
    ui.label(RichText::new(text).size(13.5).strong().color(INK));
}

fn hint(ui: &mut Ui, text: &str) {
    ui.add(Label::new(RichText::new(text).size(11.5).color(MUTED)).wrap());
}

fn reply_tone_card(ui: &mut Ui, tone: &mut ReplyTone, language: Language) {
    card(ui, |ui| {
        heading(ui, language.text("Ton de mes messages"));
        segments(
            ui,
            tone,
            [
                (language.text("Abrégé"), ReplyTone::Short),
                (language.text("Naturel"), ReplyTone::Natural),
                (language.text("Familier"), ReplyTone::Casual),
                (language.text("Soutenu"), ReplyTone::Formal),
            ],
        );
        let detail = match tone {
            ReplyTone::Short => "Abréviations courantes, sans point final ajouté.",
            ReplyTone::Natural => "Style conversationnel, sans point final ajouté.",
            ReplyTone::Casual => "Ton détendu, sans point final ajouté.",
            ReplyTone::Formal => "Formulations courtoises et ponctuation standard.",
        };
        hint(ui, language.text(detail));
    });
}

#[derive(Default)]
enum UpdateAction {
    #[default]
    None,
    Check,
    Install,
}

fn updates_card(ui: &mut Ui, state: &UpdateState, error: &str, language: Language) -> UpdateAction {
    let mut choice = UpdateAction::None;
    card(ui, |ui| {
        heading(ui, language.text("Mises à jour de 3dxtrad"));
        match state {
            UpdateState::Idle => hint(ui, language.text("Recherche automatique au démarrage.")),
            UpdateState::Checking => hint(ui, language.text("Recherche d’une nouvelle version…")),
            UpdateState::Downloading {
                received, total, ..
            } => {
                if *total == 0 {
                    ui.horizontal(|ui| {
                        ui.spinner();
                        hint(ui, language.text("Connexion au serveur de téléchargement…"));
                    });
                } else {
                    let fraction = *received as f32 / *total as f32;
                    let mib = 1024.0 * 1024.0;
                    let label = if received == total {
                        language.text("Vérification de l’installateur…").into()
                    } else {
                        format!(
                            "{:.0} %   ·   {:.1} / {:.1} MiB",
                            fraction * 100.0,
                            *received as f32 / mib,
                            *total as f32 / mib
                        )
                    };
                    hint(ui, language.text("Téléchargement de la mise à jour"));
                    ui.add_space(4.0);
                    ui.add(
                        ProgressBar::new(fraction)
                            .desired_width(ui.available_width())
                            .desired_height(19.0)
                            .fill(ACCENT)
                            .text(label),
                    );
                }
            }
            UpdateState::Installing => {
                hint(ui, language.text("Installation et relance de 3dxtrad…"))
            }
            UpdateState::Result(UpdateResult::Current) => {
                hint(ui, language.text("Ta version est à jour."))
            }
            UpdateState::Result(UpdateResult::Available {
                version,
                url,
                can_install,
            }) => {
                hint(
                    ui,
                    &format!("{} · {version}", language.text("Mise à jour disponible")),
                );
                if *can_install
                    && action(ui, language.text("Installer et relancer"), 165.0, true).clicked()
                {
                    choice = UpdateAction::Install;
                }
                ui.hyperlink_to(language.text("Voir la publication GitHub ↗"), url);
            }
            UpdateState::Result(UpdateResult::Error { text }) => {
                ui.add(
                    Label::new(RichText::new(language.message(text)).size(12.0).color(PINK)).wrap(),
                );
                ui.hyperlink_to(
                    language.text("Voir la dernière publication GitHub ↗"),
                    "https://github.com/tiff75009/3dxtrad/releases/latest",
                );
            }
            UpdateState::Result(UpdateResult::Ready { .. }) => {}
        }
        if !error.is_empty() {
            ui.add(
                Label::new(
                    RichText::new(language.message(error))
                        .size(12.0)
                        .color(PINK),
                )
                .wrap(),
            );
        }
        ui.add_space(5.0);
        if ui
            .add_enabled_ui(!state.pending(), |ui| {
                action(ui, language.text("Vérifier à nouveau"), 147.0, false)
            })
            .inner
            .clicked()
        {
            choice = UpdateAction::Check;
        }
    });
    choice
}

fn model_popup_style(style: &mut Style) {
    style.visuals.window_fill = FIELD;
    style.visuals.window_stroke = Stroke::new(1.0_f32, DIVIDER);
    style.visuals.window_corner_radius = 10.into();
    style.spacing.interact_size.y = 25.0;
}

fn swatch(ui: &mut Ui, label: &str, color: &mut [u8; 3]) {
    ui.horizontal(|ui| {
        ui.color_edit_button_srgb(color).on_hover_text(label);
        ui.label(RichText::new(label).size(12.0).color(INK));
    });
}

fn appearance_card(ui: &mut Ui, appearance: &mut Appearance, language: Language) {
    card(ui, |ui| {
        ui.horizontal(|ui| {
            heading(ui, language.text("Apparence"));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if ui.small_button(language.text("Réinitialiser")).clicked() {
                    *appearance = Appearance::default();
                }
            });
        });
        ui.columns(2, |columns| {
            swatch(
                &mut columns[0],
                language.text("Fond"),
                &mut appearance.panel,
            );
            swatch(
                &mut columns[0],
                language.text("Messages reçus"),
                &mut appearance.incoming,
            );
            swatch(
                &mut columns[1],
                language.text("Accent"),
                &mut appearance.accent,
            );
            swatch(
                &mut columns[1],
                language.text("Mes messages"),
                &mut appearance.outgoing,
            );
        });
        ui.horizontal(|ui| {
            ui.label(RichText::new(language.text("Transparence")).size(12.0));
            let mut transparency = 100 - appearance.opacity.min(100);
            if ui
                .add(Slider::new(&mut transparency, 0..=60).suffix(" %"))
                .changed()
            {
                appearance.opacity = 100 - transparency;
            }
        });
        ui.add_space(3.0);
        Frame::new()
            .fill(appearance.background())
            .stroke(Stroke::new(1.0_f32, DIVIDER))
            .corner_radius(10)
            .inner_margin(8)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                for (right, text, color) in [
                    (false, language.text("Message reçu"), appearance.incoming),
                    (true, language.text("Ma réponse"), appearance.outgoing),
                ] {
                    let background = rgb(color);
                    let width = ui.available_width();
                    let (row, _) = ui.allocate_exact_size(vec2(width, 24.0), Sense::hover());
                    let painter = ui.painter();
                    let galley = painter.layout_no_wrap(
                        text.into(),
                        FontId::proportional(11.5),
                        text_on(background),
                    );
                    let size = vec2(galley.size().x + 16.0, 23.0);
                    let origin = if right {
                        pos2(row.right() - size.x, row.top())
                    } else {
                        row.min
                    };
                    painter.rect_filled(Rect::from_min_size(origin, size), 9, background);
                    let position = origin + vec2(8.0, (size.y - galley.size().y) / 2.0);
                    painter.galley(position, galley, text_on(background));
                }
                let point = ui.max_rect().right_top() + vec2(-11.0, 11.0);
                ui.painter()
                    .circle_filled(point, 5.0, rgb(appearance.accent));
            });
    });
}

fn toggle(ui: &mut Ui, label: &str, detail: &str, value: &mut bool) {
    let width = ui.available_width();
    let (rect, mut response) = ui.allocate_exact_size(vec2(width, 38.0), Sense::click());
    if response.clicked() {
        *value = !*value;
        response.mark_changed();
    }
    response
        .widget_info(|| WidgetInfo::selected(WidgetType::Checkbox, ui.is_enabled(), *value, label));
    let painter = ui.painter();
    painter.text(
        rect.left_top() + vec2(0.0, 3.0),
        Align2::LEFT_TOP,
        label,
        FontId::proportional(13.5),
        INK,
    );
    painter.text(
        rect.left_top() + vec2(0.0, 22.0),
        Align2::LEFT_TOP,
        detail,
        FontId::proportional(11.0),
        MUTED,
    );
    let track =
        Rect::from_center_size(pos2(rect.right() - 20.0, rect.center().y), vec2(39.0, 22.0));
    let t = ui.ctx().animate_bool_responsive(response.id, *value);
    let outline = if response.has_focus() || response.hovered() {
        PINK
    } else {
        BORDER
    };
    painter.rect(
        track,
        11,
        FIELD.lerp_to_gamma(ACTIVE, t),
        Stroke::new(1.0_f32, outline),
        StrokeKind::Inside,
    );
    let knob = pos2(
        lerp(track.left() + 11.0..=track.right() - 11.0, t),
        track.center().y,
    );
    painter.circle_filled(knob, 7.0, MUTED.lerp_to_gamma(PINK, t));
}

impl Panel {
    pub(super) fn settings_view(&mut self, ui: &mut Ui) {
        let language = self
            .settings_form
            .as_ref()
            .map_or(self.settings.language, |form| form.language);
        let saving = self.saving_settings;
        let mut close = false;
        let mut save = false;
        let mut update_action = UpdateAction::None;
        let size = ui.available_size();
        let mut area = ui.new_child(UiBuilder::new().id_salt("settings_surface"));
        Frame::new()
            .fill(Color32::from_rgba_unmultiplied(25, 19, 31, 246))
            .stroke(Stroke::new(1.0_f32, BORDER))
            .corner_radius(15)
            .inner_margin(14)
            .show(&mut area, |ui| {
                ui.set_min_size(size - Vec2::splat(30.0));
                ui.scope(|ui| {
                    let visuals = ui.visuals_mut();
                    visuals.window_fill = CARD;
                    visuals.extreme_bg_color = FIELD;
                    visuals.widgets.hovered.bg_fill = ACTIVE;
                    visuals.widgets.active.bg_fill = ACTIVE;
                    visuals.widgets.inactive.weak_bg_fill = FIELD;
                    visuals.widgets.inactive.bg_stroke = Stroke::new(1.0_f32, DIVIDER);
                    visuals.widgets.inactive.corner_radius = 8.into();
                    visuals.widgets.hovered.corner_radius = 8.into();
                    visuals.widgets.active.corner_radius = 8.into();
                    let (header, _) = ui.allocate_exact_size(vec2(ui.available_width(), 37.0), Sense::hover());
                    let back = Rect::from_min_size(header.left_top() + vec2(0.0, 2.0), vec2(32.0, 32.0));
                    let drag = Rect::from_min_max(pos2(back.right() + 10.0, header.top()), header.right_bottom());
                    ui.painter().text(drag.left_center(), Align2::LEFT_CENTER, language.text("Paramètres"), FontId::proportional(21.0), INK);
                    ui.painter().text(drag.right_center(), Align2::RIGHT_CENTER, format!("{} {VERSION}", language.text("Version")), FontId::proportional(11.5), MUTED);
                    if ui.interact(drag, ui.id().with("drag"), Sense::drag()).drag_started() {
                        ui.ctx().send_viewport_cmd(ViewportCommand::StartDrag);
                    }
                    ui.scope_builder(UiBuilder::new().max_rect(back).layout(Layout::top_down(Align::Min)), |ui| {
                        close = ui.add_enabled_ui(!saving, |ui| action(ui, "‹", 32.0, false).on_hover_text(language.text("Retour au chat"))).inner.clicked();
                    });
                    ui.add_space(6.0);
                    ui.add_enabled_ui(!saving, |ui| {
                        segments(ui, &mut self.settings_page, [(language.text("Interface"), Page::Interface), (language.text("Apparence"), Page::Appearance), (language.text("Traduction"), Page::Translation), (language.text("Mises à jour"), Page::Updates)]);
                        ui.add_space(10.0);
                        let scroll_height = (ui.available_height() - 70.0).max(100.0);
                        ScrollArea::vertical().id_salt(match self.settings_page { Page::Interface => "interface", Page::Appearance => "appearance", Page::Translation => "translation", Page::Updates => "updates" })
                            .max_height(scroll_height)
                            .auto_shrink([false, false])
                            .show(ui, |ui| {
                        let form = self.settings_form.as_mut().expect("settings open");
                        match self.settings_page {
                            Page::Interface => {
                                card(ui, |ui| {
                                    heading(ui, language.text("Jeu actif"));
                                    segments(ui, &mut form.game, [("3DXChat", Game::Chat), ("Match3D Reborn", Game::Match)]);
                                });
                                ui.add_space(5.0);
                                card(ui, |ui| {
                                    heading(ui, language.text("Ma langue"));
                                    let width = ui.available_width();
                                    langue::select(ui, "my_language", &mut form.language, width);
                                    hint(ui, language.text("Langue de l’interface et de tes messages."));
                                });
                                ui.add_space(5.0);
                                card(ui, |ui| {
                                    heading(ui, language.text("Position des onglets"));
                                    ui.add_space(2.0);
                                    segments(ui, &mut form.tabs_side, [(language.text("À gauche"), TabSide::Left), (language.text("À droite"), TabSide::Right)]);
                                });
                                ui.add_space(5.0);
                                card(ui, |ui| toggle(ui, language.text("Clignotement du Local"), language.text("Le compteur de non-lus reste visible."), &mut form.local_unread_flash));
                            }
                            Page::Appearance => appearance_card(ui, &mut form.appearance, language),
                            Page::Updates => {
                                update_action = updates_card(ui, &self.updates, &self.update_error, language);
                            }
                            Page::Translation => {
                                card(ui, |ui| {
                                    heading(ui, language.text("Langue du chat par défaut"));
                                    let width = ui.available_width();
                                    langue::select(ui, "default_chat_language", &mut form.partner_language, width);
                                    hint(ui, language.text("Tu peux choisir une autre langue dans chaque discussion."));
                                });
                                ui.add_space(5.0);
                                reply_tone_card(ui, &mut form.reply_tone, language);
                                ui.add_space(5.0);
                                card(ui, |ui| {
                                    heading(ui, language.text("Moteur de traduction"));
                                    ui.add_space(2.0);
                                    let mut cloud = form.provider == "openai";
                                    segments(ui, &mut cloud, [(language.text("Sur ce PC"), false), ("OpenAI", true)]);
                                    form.provider = if cloud { "openai" } else { "local" }.into();
                                });
                                if form.provider == "openai" {
                                    ui.add_space(5.0);
                                    card(ui, |ui| {
                                        heading(ui, language.text("Modèle OpenAI"));
                                        let name = OPENAI_MODELS.iter().find_map(|&(id, name)| (id == form.model).then_some(name));
                                        ComboBox::from_id_salt("openai_model")
                                            .selected_text(name.unwrap_or(language.text("Modèle personnalisé")))
                                            .width(ui.available_width())
                                            .height(176.0)
                                            .wrap_mode(TextWrapMode::Truncate)
                                            .popup_style(model_popup_style.into())
                                            .show_ui(ui, |ui| {
                                                for &(id, name) in OPENAI_MODELS {
                                                    ui.selectable_value(&mut form.model, id.into(), name);
                                                }
                                                if ui.selectable_label(name.is_none(), language.text("Identifiant personnalisé")).clicked() && name.is_some() {
                                                    form.model.clear();
                                                }
                                            });
                                        if !OPENAI_MODELS.iter().any(|&(id, _)| id == form.model) {
                                            ui.add(TextEdit::singleline(&mut form.model).hint_text(language.text("Identifiant du modèle")).desired_width(f32::INFINITY).margin(Margin::symmetric(9, 6)));
                                        }
                                        ui.add_space(4.0);
                                        ui.separator();
                                        ui.horizontal(|ui| {
                                            heading(ui, language.text("Clé API"));
                                            if self.forget_key {
                                                hint(ui, language.text("Retrait à l’enregistrement"));
                                            } else if form.has_key {
                                                ui.label(RichText::new(language.text("Configurée")).size(11.5).color(super::MINT));
                                            }
                                        });
                                        ui.horizontal(|ui| {
                                            let existing = form.has_key && !self.forget_key;
                                            let width = if form.has_key { (ui.available_width() - 77.0).max(100.0) } else { ui.available_width() };
                                            ui.add(TextEdit::singleline(&mut self.api_key).password(true)
                                                .hint_text(if existing { language.text("Remplacer la clé…") } else { "sk-…" })
                                                .desired_width(width - 18.0).margin(Margin::symmetric(9, 6)));
                                            if form.has_key && action(ui, if self.forget_key { language.text("Garder") } else { language.text("Retirer") }, 70.0, false).clicked() {
                                                self.forget_key = !self.forget_key;
                                                self.api_key.clear();
                                            }
                                        });
                                        hint(ui, language.text("Les textes sont envoyés à OpenAI et utilisent ton quota API."));
                                    });
                                    ui.add_space(5.0);
                                    card(ui, |ui| toggle(ui, language.text("Historique en Live"), language.text("Traduit aussi les messages déjà chargés."), &mut form.cloud_backlog));
                                } else if form.has_key {
                                    ui.add_space(5.0);
                                    card(ui, |ui| {
                                        ui.horizontal(|ui| {
                                            heading(ui, language.text("Clé OpenAI"));
                                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                                if action(ui, if self.forget_key { language.text("Garder") } else { language.text("Retirer") }, 70.0, false).clicked() {
                                                    self.forget_key = !self.forget_key;
                                                    self.api_key.clear();
                                                }
                                            });
                                        });
                                        if self.forget_key {
                                            hint(ui, language.text("La clé sera retirée à l’enregistrement."));
                                        }
                                    });
                                }
                            }
                        }
                            });
                    });
                    if !self.settings_error.is_empty() {
                        ui.add_space(6.0);
                        card(ui, |ui| {
                            ui.add(Label::new(RichText::new(language.message(&self.settings_error)).size(12.0).color(PINK)).wrap());
                        });
                    }
                    ui.add_space(10.0);
                    ui.separator();
                    ui.add_space(5.0);
                    ui.add_enabled_ui(!saving, |ui| {
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            save = action(ui, if saving { language.text("Enregistrement…") } else { language.text("Enregistrer") }, 123.0, true).clicked();
                            close |= action(ui, language.text("Annuler"), 82.0, false).clicked();
                        });
                    });
                });
            });
        match update_action {
            UpdateAction::Check => self.check_updates(),
            UpdateAction::Install => self.download_update(),
            UpdateAction::None => {}
        }
        if close {
            self.close_settings();
        } else if save {
            let form = self.settings_form.as_ref().expect("settings open");
            let command = json!({"action": "settings", "game": form.game, "provider": form.provider, "model": form.model,
                                "api_key": self.api_key, "forget_key": self.forget_key,
                                "cloud_backlog": form.cloud_backlog, "tabs_side": form.tabs_side,
                                "local_unread_flash": form.local_unread_flash,
                                "appearance": form.appearance, "reply_tone": form.reply_tone,
                                "language": form.language, "partner_language": form.partner_language});
            self.settings_error.clear();
            self.saving_settings = self.send(command);
            if !self.saving_settings {
                self.settings_error = "Le moteur de traduction est indisponible.".into();
            }
        }
    }
}
