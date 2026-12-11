use std::{
    mem::zeroed,
    ptr::null_mut,
    sync::atomic::{AtomicBool, Ordering},
};
use windows_sys::Win32::{
    Foundation::{HWND, LPARAM, LRESULT, RECT, WPARAM},
    Graphics::Gdi::*,
    System::LibraryLoader::GetModuleHandleW,
    UI::WindowsAndMessaging::*,
};

static CLICKED: AtomicBool = AtomicBool::new(false);
const WIDTH: i32 = 91;
const HEIGHT: i32 = 30;

pub struct Hover(HWND);

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

impl Hover {
    pub fn new() -> Self {
        unsafe {
            let instance = GetModuleHandleW(std::ptr::null());
            let class = wide("RommiaRustTranslationHover");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(handle_event),
                hInstance: instance,
                lpszClassName: class.as_ptr(),
                hCursor: LoadCursorW(null_mut(), IDC_HAND),
                ..zeroed()
            };
            RegisterClassW(&wc);
            let hwnd = CreateWindowExW(
                WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
                class.as_ptr(),
                class.as_ptr(),
                WS_POPUP,
                0,
                0,
                WIDTH,
                HEIGHT,
                null_mut(),
                null_mut(),
                instance,
                std::ptr::null(),
            );
            if !hwnd.is_null() {
                let region = CreateRoundRectRgn(0, 0, WIDTH + 1, HEIGHT + 1, 16, 16);
                if SetWindowRgn(hwnd, region, 0) == 0 {
                    DeleteObject(region);
                }
            }
            Self(hwnd)
        }
    }

    pub fn show(&self, x: i32, y: i32) {
        unsafe {
            SetWindowPos(
                self.0,
                HWND_TOPMOST,
                x,
                y,
                WIDTH,
                HEIGHT,
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
        }
    }

    pub fn hide(&self) {
        unsafe {
            ShowWindow(self.0, SW_HIDE);
        }
    }

    pub fn clicked(&self) -> bool {
        CLICKED.swap(false, Ordering::Relaxed)
    }
}

impl Drop for Hover {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}

unsafe extern "system" fn handle_event(hwnd: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe {
        match message {
            WM_MOUSEACTIVATE => return MA_NOACTIVATE as LRESULT,
            WM_LBUTTONUP => {
                CLICKED.store(true, Ordering::Relaxed);
                return 0;
            }
            WM_PAINT => {
                let mut paint: PAINTSTRUCT = zeroed();
                let dc = BeginPaint(hwnd, &mut paint);
                let brush = CreateSolidBrush(0x342840);
                let bounds = RECT {
                    left: 0,
                    top: 0,
                    right: WIDTH,
                    bottom: HEIGHT,
                };
                FillRect(dc, &bounds, brush);
                DeleteObject(brush);
                SetBkMode(dc, TRANSPARENT as i32);
                SetTextColor(dc, 0xf8e3f8);
                SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT));
                let label = wide("Traduire");
                let mut rect = bounds;
                DrawTextW(
                    dc,
                    label.as_ptr(),
                    -1,
                    &mut rect,
                    DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_NOPREFIX,
                );
                EndPaint(hwnd, &paint);
                return 0;
            }
            _ => {}
        }
        DefWindowProcW(hwnd, message, w, l)
    }
}
