use eframe::egui::*;
use windows_sys::Win32::{
    Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, WPARAM},
    Graphics::{
        Dwm::{
            DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE, DWMWA_WINDOW_CORNER_PREFERENCE,
            DWMWCP_DONOTROUND, DwmSetWindowAttribute,
        },
        Gdi::{
            CombineRgn, CreateRectRgnIndirect, DeleteObject, RGN_OR, ScreenToClient, SetWindowRgn,
        },
    },
    UI::{
        HiDpi::GetDpiForWindow,
        Shell::{DefSubclassProc, RemoveWindowSubclass, SetWindowSubclass},
        WindowsAndMessaging::{
            GetClientRect, HTBOTTOMLEFT, WM_ERASEBKGND, WM_NCACTIVATE, WM_NCDESTROY, WM_NCHITTEST,
        },
    },
};

const GRIP_SIZE: f32 = 19.0;
const SUBCLASS_ID: usize = 1;

pub(super) fn configure_window(hwnd: HWND) {
    if hwnd.is_null() {
        return;
    }
    let border = DWMWA_COLOR_NONE;
    let corners = DWMWCP_DONOTROUND;
    unsafe {
        // The transparent panel draws its own border and corners. Windows 10
        // does not support these DWM attributes and leaves the window unchanged.
        DwmSetWindowAttribute(
            hwnd,
            DWMWA_BORDER_COLOR as u32,
            (&raw const border).cast(),
            size_of::<u32>() as u32,
        );
        DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE as u32,
            (&raw const corners).cast(),
            size_of::<i32>() as u32,
        );
        SetWindowSubclass(hwnd, Some(hit_test), SUBCLASS_ID, 0);
    }
}

fn pixel_rect(rect: Rect, origin: Pos2, scale: f32) -> [i32; 4] {
    [
        ((rect.left() - origin.x) * scale).floor() as i32,
        ((rect.top() - origin.y) * scale).floor() as i32,
        ((rect.right() - origin.x) * scale).ceil() as i32,
        ((rect.bottom() - origin.y) * scale).ceil() as i32,
    ]
}

pub(super) fn set_window_region(ui: &Ui, hwnd: HWND, panel: Rect, tabs: Option<Rect>) {
    if hwnd.is_null() {
        return;
    }
    let origin = ui.max_rect().min;
    let scale = ui.ctx().pixels_per_point();
    let wanted = tabs.filter(Rect::is_positive).map(|tabs| {
        [
            pixel_rect(panel, origin, scale),
            pixel_rect(tabs, origin, scale),
        ]
    });
    let id = ui.id().with("window_region");
    let current = ui.ctx().data(|data| data.get_temp::<[[i32; 4]; 2]>(id));
    if current == wanted {
        return;
    }
    // A native window region excludes the empty strip from input across processes.
    let applied = unsafe {
        if let Some([panel, tabs]) = wanted {
            let make_region = |[left, top, right, bottom]: [i32; 4]| {
                CreateRectRgnIndirect(&RECT {
                    left,
                    top,
                    right,
                    bottom,
                })
            };
            let window = make_region(panel);
            let rail = make_region(tabs);
            let success = !window.is_null()
                && !rail.is_null()
                && CombineRgn(window, window, rail, RGN_OR) != 0
                && SetWindowRgn(hwnd, window, 1) != 0;
            if !success && !window.is_null() {
                DeleteObject(window);
            }
            if !rail.is_null() {
                DeleteObject(rail);
            }
            success
        } else {
            SetWindowRgn(hwnd, std::ptr::null_mut(), 1) != 0
        }
    };
    if applied {
        ui.ctx().data_mut(|data| {
            if let Some(rects) = wanted {
                data.insert_temp(id, rects);
            } else {
                data.remove::<[[i32; 4]; 2]>(id);
            }
        });
    }
}

unsafe extern "system" fn hit_test(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
    _: usize,
    panel_left: usize,
) -> LRESULT {
    unsafe {
        match message {
            // egui paints every pixel, including the transparent background.
            WM_ERASEBKGND => return 1,
            // Preserve winit's focus tracking while suppressing frame repaint.
            WM_NCACTIVATE => return DefSubclassProc(hwnd, message, wparam, -1),
            WM_NCHITTEST => {
                let mut point = POINT {
                    x: lparam as i16 as i32,
                    y: (lparam >> 16) as i16 as i32,
                };
                let mut client = RECT::default();
                if GetClientRect(hwnd, &mut client) != 0 && ScreenToClient(hwnd, &mut point) != 0 {
                    let grip = (GRIP_SIZE * GetDpiForWindow(hwnd) as f32 / 96.0).ceil() as i32;
                    let left = panel_left as i32;
                    if (left..left + grip).contains(&point.x)
                        && (client.bottom - grip..client.bottom).contains(&point.y)
                    {
                        return HTBOTTOMLEFT as LRESULT;
                    }
                }
            }
            WM_NCDESTROY => {
                RemoveWindowSubclass(hwnd, Some(hit_test), SUBCLASS_ID);
            }
            _ => {}
        }
        DefSubclassProc(hwnd, message, wparam, lparam)
    }
}

pub(super) fn grip(ui: &Ui, hwnd: HWND, panel: Rect, ink: Color32) {
    let panel_left =
        ((panel.left() - ui.max_rect().left()) * ui.ctx().pixels_per_point()).round() as usize;
    if !hwnd.is_null() {
        unsafe {
            // Reusing the same subclass ID updates its reference data.
            SetWindowSubclass(hwnd, Some(hit_test), SUBCLASS_ID, panel_left);
        }
    }

    let detail = panel.left_bottom() + vec2(5.5, -5.5);
    for (offset, length) in [(0.0, 8.0), (3.5, 6.0)] {
        let line = detail + vec2(offset, -offset);
        ui.painter().line_segment(
            [line - vec2(0.0, length), line + vec2(length, 0.0)],
            Stroke::new(1.0_f32, ink.gamma_multiply(0.72)),
        );
    }
}
