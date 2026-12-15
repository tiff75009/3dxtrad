//! A small transparent Windows panel. Present a premultiplied bitmap instead
//! of waiting on the same graphics queue as a full-screen game.
use super::{MAX_SIZE, Panel};
use eframe::egui::{Context, ViewportBuilder, ViewportCommand, ViewportId};
use egui_software_backend::{BufferMutRef, ColorFieldOrder, EguiSoftwareRender};
use egui_winit::{
    State, WindowSettings,
    winit::{
        application::ApplicationHandler,
        event::WindowEvent,
        event_loop::{ActiveEventLoop, ControlFlow, EventLoop, EventLoopProxy},
        window::{Window, WindowId},
    },
};
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use std::{
    collections::HashMap,
    path::Path,
    ptr::null_mut,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::{HWND, POINT, SIZE},
    Graphics::Gdi::{
        AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION, CreateCompatibleDC,
        CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, HBITMAP, HDC, SelectObject,
    },
    UI::WindowsAndMessaging::{
        GWL_EXSTYLE, GetWindowLongW, SW_SHOWNOACTIVATE, SetWindowLongW, ShowWindow, ULW_ALPHA,
        UpdateLayeredWindow, WS_EX_LAYERED,
    },
};

struct Bitmap {
    dc: HDC,
    image: HBITMAP,
    previous: HBITMAP,
    bits: *mut [u8; 4],
    size: [u32; 2],
}

impl Bitmap {
    fn new([width, height]: [u32; 2]) -> Result<Self, ()> {
        if width == 0 || height == 0 || u64::from(width) * u64::from(height) > 32 * 1024 * 1024 {
            return Err(());
        }
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width as i32,
                biHeight: -(height as i32),
                biPlanes: 1,
                biBitCount: 32,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = null_mut();
        unsafe {
            let dc = CreateCompatibleDC(null_mut());
            if dc.is_null() {
                return Err(());
            }
            let image = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
            let previous = if image.is_null() {
                null_mut()
            } else {
                SelectObject(dc, image)
            };
            if previous.is_null() || bits.is_null() {
                DeleteDC(dc);
                if !image.is_null() {
                    DeleteObject(image);
                }
                return Err(());
            }
            Ok(Self {
                dc,
                image,
                previous,
                bits: bits.cast(),
                size: [width, height],
            })
        }
    }

    fn buffer(&mut self) -> BufferMutRef<'_> {
        let [w, h] = self.size.map(|n| n as usize);
        // A 32-bit top-down DIB has exactly four bytes per pixel, without row padding.
        // Its only writer is this thread and the borrow ends before presentation.
        let data = unsafe { std::slice::from_raw_parts_mut(self.bits, w * h) };
        data.fill([0; 4]);
        BufferMutRef::new(data, w, h)
    }

    fn present(&self, hwnd: HWND) -> Result<(), ()> {
        let size = SIZE {
            cx: self.size[0] as i32,
            cy: self.size[1] as i32,
        };
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        unsafe {
            let style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
            if style & WS_EX_LAYERED == 0 {
                SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_LAYERED) as i32);
            }
            if UpdateLayeredWindow(
                hwnd,
                null_mut(),
                null_mut(),
                &size,
                self.dc,
                &POINT::default(),
                0,
                &blend,
                ULW_ALPHA,
            ) == 0
            {
                return Err(());
            }
        }
        Ok(())
    }
}

impl Drop for Bitmap {
    fn drop(&mut self) {
        unsafe {
            SelectObject(self.dc, self.previous);
            DeleteObject(self.image);
            DeleteDC(self.dc);
        }
    }
}

struct Desktop {
    panel: Panel,
    window: Window,
    input: State,
    renderer: EguiSoftwareRender,
    bitmap: Option<Bitmap>,
    last_frame: Instant,
    redraw: Option<Instant>,
    save_at: Option<Instant>,
}

impl Desktop {
    fn create(app: &App<'_>, events: &ActiveEventLoop) -> Result<Self, ()> {
        let mut builder = app
            .viewport
            .clone()
            .with_visible(false)
            .with_transparent(false);
        if let Some(path) = app.path
            && let Ok(data) = std::fs::read_to_string(path)
            && let Ok(storage) = ron::from_str::<HashMap<String, String>>(&data)
            && let Some(encoded) = storage.get("window")
            && let Ok(mut settings) = ron::from_str::<WindowSettings>(encoded)
        {
            settings.clamp_size_to_sane_values(MAX_SIZE);
            settings.clamp_position_to_monitors(app.ctx.zoom_factor(), events);
            builder = settings.initialize_viewport_builder(app.ctx.zoom_factor(), events, builder);
        }
        let window = egui_winit::create_window(&app.ctx, events, &builder).map_err(|_| ())?;
        let RawWindowHandle::Win32(handle) = window.window_handle().map_err(|_| ())?.as_raw()
        else {
            return Err(());
        };
        let hwnd = handle.hwnd.get() as HWND;
        let input = State::new(
            app.ctx.clone(),
            ViewportId::ROOT,
            &window,
            Some(window.scale_factor() as f32),
            window.theme(),
            None,
        );
        // A minimized window has no egui frames, so its repaint callback can
        // stay coalesced indefinitely. Wake winit directly for engine events.
        let proxy = app.proxy.clone();
        let panel = Panel::start(hwnd, &app.ctx, app.folder, app.demo, None, move || {
            let _ = proxy.send_event(());
        });
        Ok(Self {
            window,
            input,
            panel,
            renderer: EguiSoftwareRender::new(ColorFieldOrder::Bgra),
            bitmap: None,
            last_frame: Instant::now(),
            redraw: None,
            save_at: None,
        })
    }

    fn save(&mut self, path: Option<&Path>) {
        self.save_at = None;
        let Some(path) = path else { return };
        if self.window.is_minimized() == Some(true) || self.window.inner_size().width == 0 {
            return;
        }
        // Same RON format as the OpenGL version, including mixed-DPI screen positions.
        let settings =
            WindowSettings::from_window(self.input.egui_ctx().zoom_factor(), &self.window);
        if let Ok(value) = ron::to_string(&settings)
            && let Ok(data) = ron::to_string(&HashMap::from([("window", value)]))
        {
            let tmp = path.with_extension("ron.tmp");
            if let Some(parent) = path.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            if std::fs::write(&tmp, data).is_ok() {
                let _ = std::fs::rename(tmp, path);
            }
        }
    }

    // Merge bursts of mouse movements and background messages. A click,
    // key press, scroll or resize can still request an immediate frame.
    fn request_frame(&mut self) {
        let next = self.last_frame + Duration::from_millis(10);
        if next <= Instant::now() {
            self.window.request_redraw();
        } else {
            self.redraw = Some(self.redraw.map_or(next, |t| t.min(next)));
        }
    }

    fn paint(&mut self, events: &ActiveEventLoop) -> Result<(), ()> {
        self.redraw = None;
        let ctx = self.input.egui_ctx().clone();
        let mut input = self.input.take_egui_input(&self.window);
        let size: [u32; 2] = self.window.inner_size().into();
        if size.contains(&0) || self.window.is_minimized() == Some(true) {
            return Ok(());
        }
        // Windows also supports restoring a window without activating it.
        if self.panel.hidden {
            self.panel.hidden = false;
            self.panel.focus_entry = true;
        }
        self.last_frame = Instant::now();
        egui_winit::update_viewport_info(
            input.viewports.entry(ViewportId::ROOT).or_default(),
            &ctx,
            &self.window,
            self.bitmap.is_none(),
        );
        let output = ctx.run_ui(input, |ui| {
            self.panel.tick(&ctx);
            self.panel.draw(ui);
        });
        self.input
            .handle_platform_output(&self.window, output.platform_output);
        if let Some(viewport) = output.viewport_output.get(&ViewportId::ROOT) {
            for command in &viewport.commands {
                match command {
                    ViewportCommand::Close => {
                        events.exit();
                        return Ok(());
                    }
                    ViewportCommand::StartDrag if self.window.has_focus() => {
                        let _ = self.window.drag_window();
                    }
                    ViewportCommand::Focus => self.window.focus_window(),
                    _ => {}
                }
            }
            self.redraw =
                Instant::now().checked_add(viewport.repaint_delay.max(Duration::from_millis(12)));
        }
        let first = self.bitmap.is_none();
        if self.bitmap.as_ref().is_none_or(|b| b.size != size) {
            self.bitmap = Some(Bitmap::new(size)?);
        }
        let surface = self.bitmap.as_mut().unwrap();
        let jobs = ctx.tessellate(output.shapes, output.pixels_per_point);
        self.renderer.render(
            &mut surface.buffer(),
            &jobs,
            &output.textures_delta,
            output.pixels_per_point,
        );
        if !self.panel.hidden {
            surface.present(self.panel.hwnd)?;
            if first {
                unsafe {
                    ShowWindow(self.panel.hwnd, SW_SHOWNOACTIVATE);
                }
            }
        }
        Ok(())
    }
}

struct App<'a> {
    ctx: Context,
    proxy: EventLoopProxy<()>,
    viewport: ViewportBuilder,
    folder: &'a Path,
    path: Option<&'a Path>,
    demo: bool,
    desktop: Option<Desktop>,
    failed: bool,
}

impl ApplicationHandler<()> for App<'_> {
    fn resumed(&mut self, events: &ActiveEventLoop) {
        if self.desktop.is_none() {
            match Desktop::create(self, events).and_then(|mut d| {
                d.paint(events)?;
                Ok(d)
            }) {
                Ok(desktop) => self.desktop = Some(desktop),
                _ => {
                    self.failed = true;
                    events.exit();
                }
            }
        }
    }

    fn user_event(&mut self, _: &ActiveEventLoop, _: ()) {
        if let Some(d) = &mut self.desktop {
            // Windows stops delivering WM_PAINT to minimized windows. Keep the
            // hotkey and pending send confirmations alive without painting.
            if d.window.is_minimized() == Some(true) {
                d.panel.tick(&self.ctx);
            }
            if d.window.is_minimized() != Some(true) {
                d.request_frame();
            }
        }
    }

    fn window_event(&mut self, events: &ActiveEventLoop, _: WindowId, event: WindowEvent) {
        let Some(d) = &mut self.desktop else { return };
        match event {
            WindowEvent::CloseRequested => events.exit(),
            WindowEvent::RedrawRequested => {
                if d.paint(events).is_err() {
                    self.failed = true;
                    events.exit();
                }
            }
            other => {
                if matches!(
                    other,
                    WindowEvent::Moved(_)
                        | WindowEvent::Resized(_)
                        | WindowEvent::ScaleFactorChanged { .. }
                ) {
                    d.save_at = Some(Instant::now() + Duration::from_millis(500));
                }
                if d.input.on_window_event(&d.window, &other).repaint {
                    if matches!(other, WindowEvent::CursorMoved { .. }) {
                        d.request_frame();
                    } else {
                        d.window.request_redraw();
                    }
                }
            }
        }
    }

    fn about_to_wait(&mut self, events: &ActiveEventLoop) {
        let Some(d) = &mut self.desktop else { return };
        let now = Instant::now();
        if d.save_at.is_some_and(|t| t <= now) {
            d.save(self.path);
        }
        if d.redraw.is_some_and(|t| t <= now) {
            d.redraw = None;
            d.window.request_redraw();
        }
        let next = d.redraw.into_iter().chain(d.save_at).min();
        events.set_control_flow(next.map_or(ControlFlow::Wait, ControlFlow::WaitUntil));
    }

    fn exiting(&mut self, _: &ActiveEventLoop) {
        if let Some(mut desktop) = self.desktop.take() {
            desktop.save(self.path);
        }
    }
}

pub(super) fn run(
    viewport: ViewportBuilder,
    folder: &Path,
    demo: bool,
    path: Option<&Path>,
) -> Result<(), ()> {
    let events = EventLoop::new().map_err(|_| ())?;
    let ctx = Context::default();
    let mut app = App {
        ctx,
        proxy: events.create_proxy(),
        viewport,
        folder,
        path,
        demo,
        desktop: None,
        failed: false,
    };
    events.run_app(&mut app).map_err(|_| ())?;
    if app.failed { Err(()) } else { Ok(()) }
}
