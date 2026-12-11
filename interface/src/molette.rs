use std::{cell::Cell, ptr::null_mut};

use eframe::egui::{Pos2, Rect};
use windows_sys::Win32::{
    Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM},
    Graphics::Gdi::ScreenToClient,
    System::LibraryLoader::GetModuleHandleW,
    UI::WindowsAndMessaging::{
        CallNextHookEx, GA_ROOT, GetAncestor, GetForegroundWindow, HC_ACTION, HHOOK, IsIconic,
        MSLLHOOKSTRUCT, PostMessageW, SetWindowsHookExW, UnhookWindowsHookEx, WH_MOUSE_LL,
        WM_MOUSEWHEEL, WindowFromPoint,
    },
};

#[derive(Clone, Copy)]
struct Route {
    panel: HWND,
    game: HWND,
    rect: Rect,
    scale: f32,
}

thread_local! {
    static ROUTE: Cell<Option<Route>> = const { Cell::new(None) };
}

pub(super) struct Wheel(HHOOK);

impl Default for Wheel {
    fn default() -> Self {
        Self(null_mut())
    }
}

impl Wheel {
    pub(super) fn set_target(&mut self, panel: HWND, game: HWND, rect: Rect, scale: f32) {
        if panel.is_null() || game.is_null() || !rect.is_positive() {
            self.clear();
            return;
        }
        ROUTE.set(Some(Route {
            panel,
            game,
            rect,
            scale,
        }));
        if self.0.is_null() {
            self.0 = unsafe {
                SetWindowsHookExW(
                    WH_MOUSE_LL,
                    Some(route_wheel),
                    GetModuleHandleW(null_mut()),
                    0,
                )
            };
        }
    }

    pub(super) fn clear(&mut self) {
        ROUTE.set(None);
        if !self.0.is_null() {
            unsafe { UnhookWindowsHookEx(self.0) };
            self.0 = null_mut();
        }
    }
}

impl Drop for Wheel {
    fn drop(&mut self) {
        self.clear();
    }
}

unsafe extern "system" fn route_wheel(code: i32, event: WPARAM, data: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32
        && event == WM_MOUSEWHEEL as WPARAM
        && let Some(route) = ROUTE.get()
        && unsafe { GetForegroundWindow() == route.game && IsIconic(route.panel) == 0 }
    {
        let wheel = unsafe { &*(data as *const MSLLHOOKSTRUCT) };
        let hwnd = unsafe { WindowFromPoint(wheel.pt) };
        if hwnd == route.panel || unsafe { GetAncestor(hwnd, GA_ROOT) == route.panel } {
            let mut cursor: POINT = wheel.pt;
            if unsafe { ScreenToClient(route.panel, &mut cursor) } != 0
                && route
                    .rect
                    .contains(Pos2::new(cursor.x as f32, cursor.y as f32) / route.scale)
            {
                let position = (i32::from(wheel.pt.x as u16) | (wheel.pt.y << 16)) as LPARAM;
                // Post only to our window. The physical wheel event stops here.
                if unsafe {
                    PostMessageW(
                        route.panel,
                        WM_MOUSEWHEEL,
                        wheel.mouseData as WPARAM,
                        position,
                    )
                } != 0
                {
                    return 1;
                }
            }
        }
    }
    unsafe { CallNextHookEx(null_mut(), code, event, data) }
}
