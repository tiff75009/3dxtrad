use std::{collections::HashMap, sync::OnceLock};

use eframe::egui::*;
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Language {
    #[default]
    Fr,
    En,
    Es,
    Ru,
    It,
    De,
}

impl Language {
    const ALL: [Self; 6] = [Self::Fr, Self::En, Self::Es, Self::Ru, Self::It, Self::De];

    pub(super) fn name(self) -> &'static str {
        match self {
            Self::Fr => "Français",
            Self::En => "English",
            Self::Es => "Español",
            Self::Ru => "Русский",
            Self::It => "Italiano",
            Self::De => "Deutsch",
        }
    }

    pub(super) fn text(self, french: &str) -> &str {
        type Catalog = HashMap<&'static str, [&'static str; 5]>;
        static CATALOG: OnceLock<Catalog> = OnceLock::new();
        let index = match self {
            Self::Fr => return french,
            Self::En => 0,
            Self::Es => 1,
            Self::Ru => 2,
            Self::It => 3,
            Self::De => 4,
        };
        CATALOG
            .get_or_init(|| {
                serde_json::from_str(include_str!("langues.json")).expect("language catalog")
            })
            .get(french)
            .map_or(french, |translations| translations[index])
    }

    pub(super) fn message(self, message: &str) -> String {
        for prefix in ["Erreur OpenAI", "GitHub est indisponible"] {
            if let Some(detail) = message
                .strip_prefix(prefix)
                .filter(|tail| tail.starts_with(" ("))
            {
                return format!("{}{detail}", self.text(prefix));
            }
        }
        self.text(message).to_owned()
    }
}

pub(super) fn select(ui: &mut Ui, id: &str, value: &mut Language, width: f32) {
    ComboBox::from_id_salt(id)
        .selected_text(value.name())
        .width(width)
        .show_ui(ui, |ui| {
            for language in Language::ALL {
                ui.selectable_value(value, language, language.name());
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalog_loads_and_each_language_has_its_own_settings_label() {
        let expected = [
            "Paramètres",
            "Settings",
            "Ajustes",
            "Настройки",
            "Impostazioni",
            "Einstellungen",
        ];
        for (language, label) in Language::ALL.into_iter().zip(expected) {
            assert_eq!(language.text("Paramètres"), label);
        }
        assert_eq!(
            Language::It.message("Erreur OpenAI (429)."),
            "Errore OpenAI (429)."
        );
    }

    #[test]
    fn default_fonts_cover_every_supported_language() {
        let ctx = Context::default();
        let catalog: HashMap<&str, [&str; 5]> =
            serde_json::from_str(include_str!("langues.json")).unwrap();
        let _ = ctx.run_ui(RawInput::default(), |ui| {
            ui.fonts_mut(|fonts| {
                for letter in catalog
                    .values()
                    .flatten()
                    .flat_map(|text| text.chars())
                    .filter(|c| c.is_alphabetic())
                {
                    assert!(
                        fonts.has_glyph(&FontId::proportional(14.0), letter),
                        "Missing glyph {letter}"
                    );
                }
            });
        });
    }
}
