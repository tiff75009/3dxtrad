//! Read the chat's TextMesh Pro sprite sheet from the active game installation.
//! Only the object directory, Emoji metadata and its own BC3 stream are read.
//! No game assets are bundled, sent to the translator or written to disk.
use eframe::egui::{Color32, ColorImage, Context, Rect, TextureHandle, TextureOptions, pos2, vec2};
use image::{ImageDecoder, codecs::dds::DdsDecoder};
use std::{
    collections::HashMap,
    ffi::OsString,
    fs::File,
    io::{Read, Seek, SeekFrom},
    os::windows::ffi::OsStringExt,
    path::{Path, PathBuf},
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HWND},
    System::Threading::{
        OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW,
    },
    UI::WindowsAndMessaging::GetWindowThreadProcessId,
};

pub(super) struct Sheet {
    pixels: ColorImage,
    icons: HashMap<String, Rect>,
}

pub(super) struct Atlas {
    texture: TextureHandle,
    icons: HashMap<String, Rect>,
}

impl Atlas {
    pub fn upload(ctx: &Context, sheet: Sheet) -> Self {
        Self {
            texture: ctx.load_texture("3dxchat-emoji", sheet.pixels, TextureOptions::LINEAR),
            icons: sheet.icons,
        }
    }

    pub fn lookup(&self, name: &str) -> Option<(eframe::egui::TextureId, Rect)> {
        Some((self.texture.id(), *self.icons.get(name)?))
    }
}

fn data_dir(hwnd: isize) -> Option<PathBuf> {
    let mut pid = 0;
    let mut buffer = vec![0u16; 32768];
    let mut length = buffer.len() as u32;
    unsafe {
        if GetWindowThreadProcessId(hwnd as HWND, &mut pid) == 0 {
            return None;
        }
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if handle.is_null() {
            return None;
        }
        let ok = QueryFullProcessImageNameW(handle, 0, buffer.as_mut_ptr(), &mut length);
        CloseHandle(handle);
        if ok == 0 {
            return None;
        }
    }
    let exe = PathBuf::from(OsString::from_wide(buffer.get(..length as usize)?));
    if !exe.file_name()?.eq_ignore_ascii_case("3DXChat.exe") {
        return None;
    }
    Some(exe.parent()?.join("3DXChat_Data"))
}

pub(super) fn read(hwnd: isize) -> Option<Sheet> {
    load(&data_dir(hwnd)?)
}

fn u32_at(data: &[u8], at: usize) -> Option<usize> {
    Some(u32::from_le_bytes(data.get(at..at + 4)?.try_into().ok()?) as usize)
}

fn u64_at(data: &[u8], at: usize) -> Option<u64> {
    Some(u64::from_le_bytes(data.get(at..at + 8)?.try_into().ok()?))
}

fn block(file: &mut File, offset: u64, size: usize) -> Option<Vec<u8>> {
    file.seek(SeekFrom::Start(offset)).ok()?;
    let mut bytes = vec![0; size];
    file.read_exact(&mut bytes).ok()?;
    Some(bytes)
}

// Unity serialized file v22, little-endian payload with stripped type trees.
// The directory supplies offsets, object ids and lengths even when a patch
// moves the texture or changes the sprite order.
fn load(dir: &Path) -> Option<Sheet> {
    let mut assets = File::open(dir.join("resources.assets")).ok()?;
    let header = block(&mut assets, 0, 48)?;
    if header[8..12] != 22u32.to_be_bytes() || header[16] != 0 {
        return None;
    }
    let start = u64::from_be_bytes(header[32..40].try_into().ok()?);
    if !(64..=32 * 1024 * 1024).contains(&start) {
        return None;
    }
    let meta = block(&mut assets, 48, start as usize - 48)?;
    let mut p = meta.iter().position(|&b| b == 0)? + 5;
    if *meta.get(p)? != 0 {
        return None;
    }
    let count = u32_at(&meta, p + 1)?;
    if count > 8192 {
        return None;
    }
    p += 5;
    let mut types = Vec::with_capacity(count);
    for _ in 0..count {
        let class = u32_at(&meta, p)?;
        types.push(class);
        p += if class == 114 { 39 } else { 23 };
    }
    let count = u32_at(&meta, p)?;
    p = (p + 4).next_multiple_of(4);
    let entries = meta.get(p..p + count * 24)?.as_chunks::<24>().0;
    let mut candidates = 0;
    for entry in entries {
        let size = u32_at(entry, 16)?;
        if *types.get(u32_at(entry, 20)?)? != 114 || !(176..=512 * 1024).contains(&size) {
            continue;
        }
        candidates += 1;
        if candidates > 4096 {
            return None;
        }
        let offset = start.checked_add(u64_at(entry, 8)?)?;
        if block(&mut assets, offset.checked_add(28)?, 12)? != EMOJI {
            continue;
        }
        let object = block(&mut assets, offset, size)?;
        let texture_id = u64_at(&object, 160)?;
        let positions = positions(&object)?;
        let texture = entries.iter().find(|r| u64_at(*r, 0) == Some(texture_id))?;
        let size = u32_at(texture, 16)?;
        if *types.get(u32_at(texture, 20)?)? != 28 || size < 100 {
            return None;
        }
        let texture_start = start.checked_add(u64_at(texture, 8)?)?;
        let texture = block(&mut assets, texture_start, size.min(137))?;
        if texture[..12] != *EMOJI || u32_at(&texture, 36)? != 12 {
            return None;
        }
        let width = u32_at(&texture, 20)?;
        let height = u32_at(&texture, 24)?;
        if !matches!(width, 1024 | 2048 | 4096) || height != width {
            return None;
        }
        // Match3D Reborn embeds the BC3 data directly in the Texture2D.
        // 3DXChat stores the same format in a separate resource stream.
        let len = width * height;
        let inline = u32_at(&texture, 96)?;
        let bytes = if inline >= len && inline <= size - 100 {
            block(&mut assets, texture_start.checked_add(100)?, len)?
        } else if inline == 0
            && texture.get(116..137)? == b"resources.assets.resS"
            && u32_at(&texture, 108)? >= len
        {
            let mut stream = File::open(dir.join("resources.assets.resS")).ok()?;
            block(&mut stream, u64_at(&texture, 100)?, len)?
        } else {
            return None;
        };
        let pixels = decode_bc3(&bytes, width)?;
        return pack(&pixels, width, positions);
    }
    None
}

const EMOJI: &[u8; 12] = b"\x05\0\0\0Emoji\0\0\0";
type Positions = HashMap<String, (usize, usize)>;

// TMP 1.1 character table maps names to glyph ids. Glyph coordinates use
// a bottom-left origin, as do the raw rows of the Unity texture.
fn positions(object: &[u8]) -> Option<Positions> {
    if object.get(28..40)? != EMOJI || object.get(64..69)? != b"1.1.0" {
        return None;
    }
    let count = u32_at(object, 168)?;
    if !(1..=2048).contains(&count) {
        return None;
    }
    let mut p = 172;
    let mut names = HashMap::with_capacity(count);
    for _ in 0..count {
        let id = u32_at(object, p + 8)?;
        let n = u32_at(object, p + 16)?;
        if !(1..=120).contains(&n) {
            return None;
        }
        let name = std::str::from_utf8(object.get(p + 20..p + 20 + n)?).ok()?;
        names.insert(id, name);
        p += 24 + n.next_multiple_of(4);
    }
    let glyphs = u32_at(object, p)?;
    if !(1..=2048).contains(&glyphs) {
        return None;
    }
    let mut icons = HashMap::with_capacity(count);
    for row in object.get(p + 4..p + 4 + glyphs * 64)?.as_chunks::<64>().0 {
        let Some(name) = names.get(&u32_at(row, 0)?) else {
            continue;
        };
        if u32_at(row, 32)? == 64 && u32_at(row, 36)? == 64 {
            icons
                .entry(name.to_string())
                .or_insert((u32_at(row, 24)?, u32_at(row, 28)?));
        }
    }
    (!icons.is_empty()).then_some(icons)
}

fn decode_bc3(bytes: &[u8], width: usize) -> Option<Vec<u8>> {
    // Supply the standard DDS header expected by image's DXT5 decoder.
    let mut header = [0u8; 128];
    header[..4].copy_from_slice(b"DDS ");
    for (pos, value) in [
        (4, 124),
        (8, 0x81007),
        (12, width),
        (16, width),
        (20, bytes.len()),
        (76, 32),
        (80, 4),
        (108, 0x1000),
    ] {
        header[pos..pos + 4].copy_from_slice(&(value as u32).to_le_bytes());
    }
    header[84..88].copy_from_slice(b"DXT5");
    let decoder = DdsDecoder::new(header.as_slice().chain(bytes)).ok()?;
    let mut out = vec![0; width * width * 4];
    decoder.read_image(&mut out).ok()?;
    Some(out)
}

// Filter four texels into one premultiplied pixel to keep small icons sharp
// and transparent, with a clear gutter to avoid bleeding between neighbours.
fn pack(pixels: &[u8], width: usize, positions: Positions) -> Option<Sheet> {
    const STRIDE: usize = 34;
    let columns = positions.len().isqrt() + 1;
    let size = [columns * STRIDE, positions.len().div_ceil(columns) * STRIDE];
    let mut image = ColorImage::filled(size, Color32::TRANSPARENT);
    let mut icons = HashMap::with_capacity(positions.len());
    for (i, (name, (x, y))) in positions.into_iter().enumerate() {
        if x + 64 > width || y + 64 > width {
            return None;
        }
        let left = i % columns * STRIDE + 1;
        let top = i / columns * STRIDE + 1;
        for row in 0..32 {
            for col in 0..32 {
                let first = (y + 62 - row * 2) * width + x + col * 2;
                let mut rgba = [0u32; 4];
                for idx in [first, first + 1, first + width, first + width + 1] {
                    let p = &pixels[idx * 4..idx * 4 + 4];
                    let a = p[3] as u32;
                    for k in 0..3 {
                        rgba[k] += p[k] as u32 * a;
                    }
                    rgba[3] += a;
                }
                let [r, g, b, a] = rgba;
                let avg = |v: u32| ((v + 510) / 1020) as u8;
                image.pixels[(top + row) * size[0] + left + col] =
                    Color32::from_rgba_premultiplied(avg(r), avg(g), avg(b), ((a + 2) / 4) as u8);
            }
        }
        let uv = |x: usize, y: usize| pos2(x as f32 / size[0] as f32, y as f32 / size[1] as f32);
        icons.insert(
            name,
            Rect::from_min_size(
                uv(left, top),
                vec2(32. / size[0] as f32, 32. / size[1] as f32),
            ),
        );
    }
    Some(Sheet {
        pixels: image,
        icons,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{ChatText, INK, Panel};
    use eframe::egui::{FontId, RawInput, Shape, TextFormat};

    #[test]
    fn dxt5_orientation_transparency_and_bounds() {
        let mut bytes = vec![0; 64 * 64];
        // Red opaque blocks in the bottom half. Zero alpha above.
        for block in bytes[..2048].as_chunks_mut::<16>().0 {
            block[0] = 255;
            block[8..10].copy_from_slice(&0xf800u16.to_le_bytes());
        }
        let decoded = decode_bc3(&bytes, 64).unwrap();
        let coords = |x| HashMap::from([("bra2".to_owned(), (x, 0))]);
        let sheet = pack(&decoded, 64, coords(0)).unwrap();
        assert_eq!(sheet.pixels[(16, 4)], Color32::TRANSPARENT);
        assert_eq!(sheet.pixels[(16, 28)], Color32::RED);
        assert!(pack(&decoded, 64, coords(1)).is_none());
        assert!(positions(&[0; 80]).is_none());
        assert!(decode_bc3(&bytes[..1000], 64).is_none());
    }

    #[test]
    fn same_sprite_twice_in_wrapped_translated_emote_and_quote() {
        let ctx = Context::default();
        let mut panel = Panel::empty(std::ptr::null_mut(), None);
        panel.load_demo();
        panel.atlas = Some(Atlas::upload(
            &ctx,
            Sheet {
                pixels: ColorImage::filled([8, 8], Color32::RED),
                icons: HashMap::from([(
                    "bra2".into(),
                    Rect::from_min_max(pos2(0., 0.), pos2(1., 1.)),
                )]),
            },
        ));
        let text = ChatText::Runs(vec![
            (None, "<sprite name=\"bra2\"> ".into()),
            (Some("#33f098".into()), "Vole et récupère un objet ".into()),
            (None, "<sprite name=\"bra2\">".into()),
        ]);
        let show = |truncate| {
            ctx.run_ui(RawInput::default(), |ui| {
                ui.set_width(145.);
                panel
                    .bubble_text(
                        &text,
                        "Dayne",
                        TextFormat::simple(FontId::proportional(14.), INK),
                    )
                    .show(ui, truncate);
            })
        };
        let boxes = |output: eframe::egui::FullOutput| {
            output
                .shapes
                .iter()
                .filter_map(|s| match &s.shape {
                    Shape::Mesh(m)
                        if m.texture_id == panel.atlas.as_ref().unwrap().texture.id() =>
                    {
                        Some(m.calc_bounds())
                    }
                    _ => None,
                })
                .collect::<Vec<_>>()
        };
        let rects = boxes(show(false));
        assert_eq!(rects.len(), 2);
        assert!(rects[0].bottom() <= rects[1].top() + 0.1);
        assert_eq!(boxes(show(true)).len(), 1);
        assert_eq!(
            panel.copy_message(&text),
            "‹bra2› Vole et récupère un objet ‹bra2›"
        );
        panel.draft = "/me sourit".into();
        panel.emoji_drafts.insert(
            panel.chat.clone(),
            vec![crate::GameEmoji {
                name: "bra2".into(),
                label: "bra2".into(),
                glyph: String::new(),
                basic: false,
            }],
        );
        assert_eq!(panel.reply_source(), r#"/me sourit <sprite name="bra2">"#);
        panel.draft = "/roll12".into();
        assert_eq!(panel.reply_source(), "/roll12");
    }

    #[test]
    #[ignore = "requires a running local game and its window handle"]
    fn installed_chat_sheet() {
        let start = std::time::Instant::now();
        let sheet = if let Some(dir) = std::env::var_os("THREEDXTRAD_TEST_DATA") {
            load(Path::new(&dir))
        } else {
            let hwnd = std::env::var("THREEDXTRAD_TEST_HWND")
                .unwrap()
                .parse()
                .unwrap();
            read(hwnd)
        }
        .expect("chat sheet unavailable");
        println!(
            "{} icons, {:?}, {:?}",
            sheet.icons.len(),
            sheet.pixels.size,
            start.elapsed()
        );
        for name in ["bra2", "winking-face_1F609", "face-with-tears-of-joy_1F602"] {
            assert!(sheet.icons.contains_key(name), "{name}");
        }
    }
}
