use std::{
    cell::Cell,
    ptr::null_mut,
    sync::{
        Arc, Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread::{self, JoinHandle},
};

use eframe::egui::{Pos2, Rect};
use windows_sys::Win32::{
    Foundation::{HWND, LPARAM, LRESULT, POINT, WPARAM},
    Graphics::Gdi::ClientToScreen,
    System::LibraryLoader::GetModuleHandleW,
    UI::WindowsAndMessaging::{
        CallNextHookEx, GetCursorPos, GetForegroundWindow, GetMessageW, HC_ACTION, HHOOK, IsIconic,
        KillTimer, MSG, MSLLHOOKSTRUCT, PostMessageW, SetTimer, SetWindowsHookExW,
        UnhookWindowsHookEx, WH_MOUSE_LL, WM_MOUSEWHEEL, WM_TIMER, WindowFromPoint,
    },
};

#[derive(Clone, Copy, PartialEq)]
struct Target {
    panel: usize,
    game: usize,
    rect: Rect,
    scale: f32,
}

#[derive(Clone, Copy)]
struct Route {
    panel: HWND,
    game: HWND,
    screen_rect: Rect,
}

impl Target {
    fn hovered(self) -> Option<Route> {
        let panel = self.panel as HWND;
        let game = self.game as HWND;
        let mut origin = POINT::default();
        let mut cursor = POINT::default();
        unsafe {
            if GetForegroundWindow() != game
                || IsIconic(panel) != 0
                || ClientToScreen(panel, &mut origin) == 0
                || GetCursorPos(&mut cursor) == 0
            {
                return None;
            }
        }
        let screen_rect =
            Rect::from_min_max(self.rect.min * self.scale, self.rect.max * self.scale)
                .translate(eframe::egui::vec2(origin.x as f32, origin.y as f32));
        if screen_rect.contains(Pos2::new(cursor.x as f32, cursor.y as f32))
            && unsafe { WindowFromPoint(cursor) == panel }
        {
            Some(Route {
                panel,
                game,
                screen_rect,
            })
        } else {
            None
        }
    }
}

thread_local! {
    static ROUTE: Cell<Option<Route>> = const { Cell::new(None) };
}

#[derive(Default)]
struct Input {
    target: Mutex<Option<Target>>,
    stopping: AtomicBool,
}

#[derive(Default)]
pub(super) struct Wheel {
    input: Arc<Input>,
    worker: Option<JoinHandle<()>>,
}

impl Wheel {
    pub(super) fn set_target(&mut self, panel: HWND, game: HWND, rect: Rect, scale: f32) {
        if panel.is_null() || game.is_null() || !rect.is_positive() {
            self.clear();
            return;
        }
        if let Ok(mut target) = self.input.target.lock() {
            *target = Some(Target {
                panel: panel as usize,
                game: game as usize,
                rect,
                scale,
            });
        }
        if self.worker.is_none() {
            let input = self.input.clone();
            self.worker = thread::Builder::new()
                .name("3dxtrad-wheel".into())
                .spawn(move || run(&input))
                .ok();
        }
    }

    pub(super) fn clear(&mut self) {
        if let Ok(mut target) = self.input.target.lock() {
            *target = None;
        }
    }
}

impl Drop for Wheel {
    fn drop(&mut self) {
        self.input.stopping.store(true, Ordering::Relaxed);
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

fn run(input: &Input) {
    // The mouse hook must never wait for the renderer to pump messages.
    let timer = unsafe { SetTimer(null_mut(), 0, 25, None) };
    if timer == 0 {
        return;
    }
    let mut message = MSG::default();
    let mut hook: HHOOK = null_mut();
    while unsafe { GetMessageW(&mut message, null_mut(), 0, 0) } > 0 {
        if input.stopping.load(Ordering::Relaxed) {
            break;
        }
        if message.message != WM_TIMER || message.wParam != timer {
            continue;
        }
        let Ok(current) = input.target.try_lock() else {
            continue;
        };
        let target = *current;
        drop(current);
        let route = target.and_then(Target::hovered);
        ROUTE.set(route);
        if route.is_some() && hook.is_null() {
            hook = unsafe {
                SetWindowsHookExW(
                    WH_MOUSE_LL,
                    Some(route_wheel),
                    GetModuleHandleW(null_mut()),
                    0,
                )
            };
        } else if route.is_none() && !hook.is_null() {
            unsafe { UnhookWindowsHookEx(hook) };
            hook = null_mut();
        }
    }
    if !hook.is_null() {
        unsafe { UnhookWindowsHookEx(hook) };
    }
    unsafe { KillTimer(null_mut(), timer) };
}

unsafe extern "system" fn route_wheel(code: i32, event: WPARAM, data: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32
        && event == WM_MOUSEWHEEL as WPARAM
        && let Some(route) = ROUTE.get()
        && unsafe { GetForegroundWindow() == route.game && IsIconic(route.panel) == 0 }
    {
        let wheel = unsafe { &*(data as *const MSLLHOOKSTRUCT) };
        if route
            .screen_rect
            .contains(Pos2::new(wheel.pt.x as f32, wheel.pt.y as f32))
            && unsafe { WindowFromPoint(wheel.pt) == route.panel }
        {
            let position = (i32::from(wheel.pt.x as u16) | (wheel.pt.y << 16)) as LPARAM;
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
    unsafe { CallNextHookEx(null_mut(), code, event, data) }
}
