import io
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import cv2
import numpy as np
from PIL import Image, ImageTk
import customtkinter as ctk
from simple_lama_inpainting import SimpleLama


# Black & Gold Theme Palette
BG_DARK = "#0a0a0c"
BG_PANEL = "#121215"
BG_SUBBAR = "#0e0e11"
BG_INPUT = "#19191d"
BORDER_GOLD = "#2f2a18"
GOLD = "#d4af37"
GOLD_HOVER = "#b89428"
GOLD_LIGHT = "#f5d76e"
TEXT_MAIN = "#f4f4f6"
TEXT_MUTED = "#a3a3ad"
GREEN_OK = "#10b981"
GREEN_HOVER = "#059669"
RED_BAD = "#ef4444"
RED_HOVER = "#dc2626"

DPI_DEFAULT = 300  # Forms & printing ke liye standard 300 DPI

# (min_bytes, max_bytes) | None = Original | "custom" = user input
SIZE_PRESETS = {
    "Original (Best)": None,
    "Sign (10-20 KB)": (10 * 1024, 20 * 1024),
    "Photo (20-50 KB)": (20 * 1024, 50 * 1024),
    "Photo (50-150 KB)": (50 * 1024, 150 * 1024),
    "Under 500 KB": (0, 500 * 1024),
    "Under 1 MB": (0, 1024 * 1024),
    "Under 3 MB": (0, 3 * 1024 * 1024),
    "Under 5 MB": (0, 5 * 1024 * 1024),
    "Custom Size": "custom",
}

# (out_w_px, out_h_px) | None = Free crop | "custom" = user input
CROP_PRESETS = {
    "Free Crop": None,
    "Passport (3.5×4.5 cm)": (413, 531),      # 3.5 × 4.5 cm @ 300 DPI
    "Form Photo (200×230 px)": (200, 230),
    "Form Sign (140×60 px)": (140, 60),
    "Square (1:1)": (1080, 1080),
    "Portrait (4:5)": (1080, 1350),
    "Wide (16:9)": (1920, 1080),
    "Custom (W×H)": "custom",
}


def format_bytes(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{max(1, round(num_bytes / 1024))} KB"


def compress_to_range(bgr_img: np.ndarray, size_range, ext: str = ".jpg"):
    """
    Target range (min_bytes, max_bytes) ke andar image compress karta hai.
    3MB/5MB jaise targets par 4K resolution preserve rakhta hai; 10-20KB jaise
    chhote targets par quality aur gentle downscale se range hit karta hai.
    """
    rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    w, h = pil_img.size

    if size_range is None:
        buf = io.BytesIO()
        ext_l = ext.lower()
        fmt = "PNG" if ext_l == ".png" else ("WEBP" if ext_l == ".webp" else "JPEG")
        save_kwargs = {"dpi": (DPI_DEFAULT, DPI_DEFAULT)}
        if fmt in ("JPEG", "WEBP"):
            save_kwargs["quality"] = 95
        pil_img.save(buf, format=fmt, **save_kwargs)
        return buf.getvalue(), w, h, 95, ext

    min_bytes, max_bytes = size_range

    def try_encode(im: Image.Image, q: int) -> bytes:
        b = io.BytesIO()
        im.save(
            b,
            format="JPEG",
            quality=q,
            optimize=True,
            dpi=(DPI_DEFAULT, DPI_DEFAULT),
        )
        return b.getvalue()

    # 1. Original resolution par binary search quality
    low, high = 20, 98
    best_data = None
    best_q = 85
    while low <= high:
        mid = (low + high) // 2
        data = try_encode(pil_img, mid)
        if len(data) <= max_bytes:
            best_data = data
            best_q = mid
            low = mid + 1
        else:
            high = mid - 1

    if best_data is not None:
        return best_data, w, h, best_q, ".jpg"

    # 2. Chhote targets (10-20 KB / 20-50 KB) ke liye downscale + quality adjust
    scale = 0.88
    cur_img = pil_img
    while scale >= 0.15:
        nw, nh = max(60, int(w * scale)), max(30, int(h * scale))
        cur_img = pil_img.resize((nw, nh), Image.Resampling.LANCZOS)
        for q in (85, 72, 60, 48, 35, 25):
            data = try_encode(cur_img, q)
            if len(data) <= max_bytes:
                if min_bytes and len(data) < min_bytes:
                    for q_up in range(q + 3, 99, 3):
                        d_up = try_encode(cur_img, q_up)
                        if len(d_up) <= max_bytes:
                            data, q = d_up, q_up
                        else:
                            break
                return data, nw, nh, q, ".jpg"
        scale -= 0.10

    data = try_encode(cur_img, 20)
    return data, cur_img.size[0], cur_img.size[1], 20, ".jpg"


class ImageStudioFrame(ctk.CTkFrame):
    def __init__(self, master, set_status_cb=None, initial_image_path=None):
        super().__init__(master, fg_color=BG_DARK, corner_radius=0)
        self.set_status = set_status_cb or (lambda msg: None)

        self.simple_lama = None
        self.image_path = None
        self.orig_img = None
        self.current_result = None
        self.orig_file_size = 0
        self.history = []
        self.mask = None
        self.scale = 1.0
        self.offset_x = 0
        self.offset_y = 0
        self.disp_w = 0
        self.disp_h = 0
        self.brush_size = 24
        self.last_x, self.last_y = None, None
        self.is_processing = False

        # Crop state
        self.mode = "brush"
        self.crop_start = None
        self.crop_box_canvas = None

        self.toast_after_id = None
        self.save_btn_after_id = None
        self._resize_after_id = None

        self._build_ui()
        threading.Thread(target=self._init_lama, args=(initial_image_path,), daemon=True).start()

    def _init_lama(self, initial_image_path):
        try:
            self.simple_lama = SimpleLama()
            self.after(0, lambda: self.set_status("Photo Studio ready  |  Open an image to start"))
            if initial_image_path and os.path.isfile(initial_image_path):
                self.after(0, lambda: self.load_image(initial_image_path))
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("AI Engine Error", f"LaMa load error:\n{e}"))

    def _build_ui(self):
        # --- Row 1: Primary Tools ---
        bar1 = ctk.CTkFrame(self, height=52, corner_radius=0, fg_color=BG_PANEL, border_width=1, border_color=BORDER_GOLD)
        bar1.pack(side=tk.TOP, fill=tk.X)
        bar1.pack_propagate(False)

        self.btn_open = ctk.CTkButton(
            bar1, text="Open Photo", width=100, height=32, corner_radius=8,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            text_color=TEXT_MAIN, font=ctk.CTkFont(size=12, weight="bold"), command=self.open_dialog
        )
        self.btn_open.pack(side=tk.LEFT, padx=(10, 5), pady=9)

        brush_box = ctk.CTkFrame(bar1, fg_color=BG_INPUT, corner_radius=8, border_width=1, border_color=BORDER_GOLD)
        brush_box.pack(side=tk.LEFT, padx=4)
        ctk.CTkLabel(brush_box, text="Brush", font=ctk.CTkFont(size=12, weight="bold"), text_color=GOLD_LIGHT).pack(side=tk.LEFT, padx=(9, 4))
        self.brush_slider = ctk.CTkSlider(
            brush_box, from_=6, to=90, width=96, height=16,
            button_color=GOLD, button_hover_color=GOLD_LIGHT, progress_color=GOLD,
            command=self._on_brush_change
        )
        self.brush_slider.set(self.brush_size)
        self.brush_slider.pack(side=tk.LEFT, padx=(0, 5), pady=7)
        self.brush_lbl = ctk.CTkLabel(brush_box, text=f"{self.brush_size}px", width=34, font=ctk.CTkFont(size=11), text_color=TEXT_MAIN)
        self.brush_lbl.pack(side=tk.LEFT, padx=(0, 7))

        self.btn_erase = ctk.CTkButton(
            bar1, text="Erase Object", width=112, height=32, corner_radius=8,
            fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#0a0a0c",
            font=ctk.CTkFont(size=12, weight="bold"), command=self.run_ai_threaded
        )
        self.btn_erase.pack(side=tk.LEFT, padx=5)

        self.btn_crop = ctk.CTkButton(
            bar1, text="Crop Tool", width=86, height=32, corner_radius=8,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            text_color=TEXT_MAIN, font=ctk.CTkFont(size=12, weight="bold"), command=self.toggle_crop_mode
        )
        self.btn_crop.pack(side=tk.LEFT, padx=4)

        self.btn_apply_crop = ctk.CTkButton(
            bar1, text="Apply Crop", width=86, height=32, corner_radius=8,
            fg_color=GREEN_OK, hover_color=GREEN_HOVER, text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"), command=self.apply_crop
        )
        self.btn_cancel_crop = ctk.CTkButton(
            bar1, text="Cancel", width=62, height=32, corner_radius=8,
            fg_color=RED_BAD, hover_color=RED_HOVER, text_color="#ffffff",
            font=ctk.CTkFont(size=12, weight="bold"), command=self.cancel_crop
        )

        self.btn_undo = ctk.CTkButton(
            bar1, text="Undo", width=62, height=32, corner_radius=8,
            fg_color=BG_INPUT, hover_color="#28261e", text_color=TEXT_MAIN,
            font=ctk.CTkFont(size=12), command=self.undo
        )
        self.btn_undo.pack(side=tk.LEFT, padx=4)

        self.btn_compare = ctk.CTkButton(
            bar1, text="Hold: Before", width=90, height=32, corner_radius=8,
            fg_color=BG_INPUT, hover_color="#28261e", text_color=TEXT_MAIN,
            font=ctk.CTkFont(size=12)
        )
        self.btn_compare.pack(side=tk.LEFT, padx=4)
        self.btn_compare.bind("<ButtonPress-1>", lambda e: self.show_before())
        self.btn_compare.bind("<ButtonRelease-1>", lambda e: self.render_canvas())

        # Live Info Badge (Right)
        self.info_badge = ctk.CTkLabel(
            bar1, text="No Image Loaded",
            fg_color=BG_INPUT, corner_radius=8, padx=12, pady=5,
            font=ctk.CTkFont(size=12, weight="bold"), text_color=GOLD_LIGHT
        )
        self.info_badge.pack(side=tk.RIGHT, padx=10)

        # --- Row 2: Dimensions (px/cm/inch) + Size Reducer (KB/MB) + Save ---
        bar2 = ctk.CTkFrame(self, height=48, corner_radius=0, fg_color=BG_SUBBAR, border_width=1, border_color=BORDER_GOLD)
        bar2.pack(side=tk.TOP, fill=tk.X)
        bar2.pack_propagate(False)

        ctk.CTkLabel(bar2, text="Dimension:", font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT_MUTED).pack(side=tk.LEFT, padx=(10, 4))
        self.crop_preset_var = ctk.StringVar(value="Free Crop")
        self.crop_menu = ctk.CTkOptionMenu(
            bar2, values=list(CROP_PRESETS.keys()), variable=self.crop_preset_var,
            width=150, height=28, corner_radius=7,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER,
            text_color=TEXT_MAIN, command=self._on_crop_preset_change
        )
        self.crop_menu.pack(side=tk.LEFT, padx=4)

        self.custom_dim_frame = ctk.CTkFrame(bar2, fg_color="transparent")
        self.entry_w = ctk.CTkEntry(self.custom_dim_frame, width=46, height=26, placeholder_text="W", fg_color=BG_INPUT, border_color=BORDER_GOLD)
        self.entry_w.pack(side=tk.LEFT, padx=2)
        ctk.CTkLabel(self.custom_dim_frame, text="×", text_color=GOLD_LIGHT).pack(side=tk.LEFT)
        self.entry_h = ctk.CTkEntry(self.custom_dim_frame, width=46, height=26, placeholder_text="H", fg_color=BG_INPUT, border_color=BORDER_GOLD)
        self.entry_h.pack(side=tk.LEFT, padx=2)
        self.dim_unit_var = ctk.StringVar(value="cm")
        self.dim_unit_menu = ctk.CTkOptionMenu(
            self.custom_dim_frame, values=["px", "cm", "inch"], variable=self.dim_unit_var,
            width=60, height=26, corner_radius=6,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER, text_color=TEXT_MAIN
        )
        self.dim_unit_menu.pack(side=tk.LEFT, padx=2)

        ctk.CTkLabel(bar2, text="Size:", font=ctk.CTkFont(size=12, weight="bold"), text_color=TEXT_MUTED).pack(side=tk.LEFT, padx=(10, 4))
        self.size_var = ctk.StringVar(value="Original (Best)")
        self.size_menu = ctk.CTkOptionMenu(
            bar2, values=list(SIZE_PRESETS.keys()), variable=self.size_var,
            width=138, height=28, corner_radius=7,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER,
            text_color=TEXT_MAIN, command=self._on_size_preset_change
        )
        self.size_menu.pack(side=tk.LEFT, padx=4)

        self.custom_size_frame = ctk.CTkFrame(bar2, fg_color="transparent")
        self.custom_size_entry = ctk.CTkEntry(
            self.custom_size_frame, width=56, height=26, placeholder_text="Max",
            fg_color=BG_INPUT, border_color=BORDER_GOLD
        )
        self.custom_size_entry.pack(side=tk.LEFT, padx=2)
        self.custom_size_entry.bind("<Return>", lambda e: self.update_estimate_async())
        self.custom_size_entry.bind("<FocusOut>", lambda e: self.update_estimate_async())
        self.size_unit_var = ctk.StringVar(value="KB")
        self.size_unit_menu = ctk.CTkOptionMenu(
            self.custom_size_frame, values=["KB", "MB"], variable=self.size_unit_var,
            width=56, height=26, corner_radius=6,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER,
            text_color=TEXT_MAIN, command=lambda _: self.update_estimate_async()
        )
        self.size_unit_menu.pack(side=tk.LEFT, padx=2)

        self.est_label = ctk.CTkLabel(bar2, text="Est.: —", font=ctk.CTkFont(size=11), text_color=GOLD_LIGHT)
        self.est_label.pack(side=tk.LEFT, padx=8)

        # Right Save Controls
        self.btn_save_as = ctk.CTkButton(
            bar2, text="Export / Save As", width=120, height=30, corner_radius=8,
            fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#0a0a0c",
            font=ctk.CTkFont(size=12, weight="bold"), command=self.save_as
        )
        self.btn_save_as.pack(side=tk.RIGHT, padx=(6, 10))

        self.btn_save = ctk.CTkButton(
            bar2, text="Save", width=86, height=30, corner_radius=8,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=GOLD,
            text_color=GOLD_LIGHT, font=ctk.CTkFont(size=12, weight="bold"), command=self.save_overwrite
        )
        self.btn_save.pack(side=tk.RIGHT, padx=4)

        # --- Full-Size Canvas Workspace ---
        self.workspace = ctk.CTkFrame(self, fg_color=BG_DARK, corner_radius=0)
        self.workspace.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)

        self.canvas = tk.Canvas(
            self.workspace, bg="#111114", highlightthickness=1,
            highlightbackground=BORDER_GOLD, cursor="arrow"
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Toast Popup
        self.toast = ctk.CTkLabel(
            self.workspace, text="", width=380, height=36, corner_radius=10,
            fg_color="#065f46", text_color="#ecfdf5",
            font=ctk.CTkFont(size=12, weight="bold")
        )

        # Bindings (canvas resize directly handles centering)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("cursor_ring"))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        self.after(60, self._draw_placeholder)

    def _on_crop_preset_change(self, val):
        if val == "Custom (W×H)":
            self.custom_dim_frame.pack(side=tk.LEFT, padx=4, after=self.crop_menu)
        else:
            self.custom_dim_frame.pack_forget()
        if self.current_result is not None and val != "Free Crop" and self.mode != "crop":
            self.toggle_crop_mode()

    def _on_size_preset_change(self, val):
        if val == "Custom Size":
            self.custom_size_frame.pack(side=tk.LEFT, padx=4, after=self.size_menu)
        else:
            self.custom_size_frame.pack_forget()
        self.update_estimate_async()

    def _get_target_dimensions(self):
        preset = self.crop_preset_var.get()
        val = CROP_PRESETS.get(preset)
        if val == "custom":
            try:
                tw = float(self.entry_w.get().strip())
                th = float(self.entry_h.get().strip())
                unit = self.dim_unit_var.get()
                if unit == "inch":
                    tw, th = tw * DPI_DEFAULT, th * DPI_DEFAULT
                elif unit == "cm":
                    tw, th = (tw / 2.54) * DPI_DEFAULT, (th / 2.54) * DPI_DEFAULT
                pw, ph = round(tw), round(th)
                if pw >= 20 and ph >= 20:
                    return (pw, ph)
            except Exception:
                return None
            return None
        return val

    def _get_size_range(self):
        preset = self.size_var.get()
        val = SIZE_PRESETS.get(preset)
        if val == "custom":
            try:
                num = float(self.custom_size_entry.get().strip())
                unit = self.size_unit_var.get()
                if num > 0:
                    total_bytes = int(num * 1024 * 1024) if unit == "MB" else int(num * 1024)
                    if total_bytes >= 5 * 1024:
                        return (0, total_bytes)
            except Exception:
                return None
            return None
        return val

    def show_toast(self, message: str, color: str = "#065f46"):
        self.toast.configure(text=message, fg_color=color)
        self.toast.place(relx=0.5, rely=0.93, anchor=tk.CENTER)
        if self.toast_after_id:
            self.after_cancel(self.toast_after_id)
        self.toast_after_id = self.after(2600, self.toast.place_forget)

    def _on_brush_change(self, val):
        self.brush_size = int(val)
        self.brush_lbl.configure(text=f"{self.brush_size}px")

    def _on_wheel(self, event):
        if self.current_result is None or self.mode != "brush":
            return
        delta = 4 if event.delta > 0 else -4
        new_size = max(6, min(90, self.brush_size + delta))
        self.brush_size = new_size
        self.brush_slider.set(new_size)
        self.brush_lbl.configure(text=f"{new_size}px")
        self._update_cursor_ring(event)

    def _on_motion(self, event):
        if self.current_result is not None and self.mode == "brush":
            self._update_cursor_ring(event)
        else:
            self.canvas.delete("cursor_ring")

    def _update_cursor_ring(self, event):
        self.canvas.delete("cursor_ring")
        r = self.brush_size // 2
        self.canvas.create_oval(
            event.x - r, event.y - r, event.x + r, event.y + r,
            outline=GOLD, width=2, tags="cursor_ring"
        )

    def _clamp_to_image(self, x, y):
        x = max(self.offset_x, min(self.offset_x + self.disp_w, x))
        y = max(self.offset_y, min(self.offset_y + self.disp_h, y))
        return x, y

    def open_dialog(self):
        path = filedialog.askopenfilename(
            title="Open Image — Gy Studio",
            filetypes=[("Image Files", "*.jpg *.jpeg *.png *.webp *.bmp")]
        )
        if path:
            self.load_image(path)

    def load_image(self, path):
        img = cv2.imread(path)
        if img is None:
            messagebox.showerror("Error", f"Image open nahi ho payi:\n{path}")
            return
        self.image_path = path
        self.orig_img = img
        self.current_result = img.copy()
        self.orig_file_size = os.path.getsize(path) if os.path.exists(path) else 0
        self.history = []
        h, w = img.shape[:2]
        self.mask = np.zeros((h, w), dtype=np.uint8)
        self.cancel_crop()
        self.canvas.configure(cursor="none")
        self._refresh_info_badge()
        self.render_canvas()
        self.update_estimate_async()
        self.set_status(f"Loaded: {os.path.basename(path)}  •  {w} × {h} px  •  {format_bytes(self.orig_file_size)}")

    def _refresh_info_badge(self):
        if self.current_result is None:
            self.info_badge.configure(text="No Image Loaded")
            return
        h, w = self.current_result.shape[:2]
        tag = " (4K)" if max(w, h) >= 3840 else (" (HD)" if max(w, h) >= 1920 else "")
        self.info_badge.configure(text=f"{format_bytes(self.orig_file_size)}  •  {w}×{h}{tag}")

    def _draw_placeholder(self):
        if self.current_result is not None:
            return
        self.canvas.delete("all")
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 50 or ch < 50:
            return
        cx, cy = cw // 2, ch // 2
        self.canvas.create_text(
            cx, cy - 16, text="Click 'Open Photo' (Ctrl+O) to load an image",
            fill=GOLD_LIGHT, font=("Segoe UI", 14, "bold"), tags="placeholder"
        )
        self.canvas.create_text(
            cx, cy + 16, text="px / cm / inch • 10–20 KB / 20–50 KB / 50–150 KB / MB • AI Eraser",
            fill=TEXT_MUTED, font=("Segoe UI", 11), tags="placeholder"
        )

    def _on_canvas_resize(self, event):
        if self.current_result is None:
            self._draw_placeholder()
            return
        if self._resize_after_id:
            self.after_cancel(self._resize_after_id)
        self._resize_after_id = self.after(100, self.render_canvas)

    def render_canvas(self):
        if self.current_result is None:
            self._draw_placeholder()
            return
        cw = max(200, self.canvas.winfo_width())
        ch = max(140, self.canvas.winfo_height())

        h, w = self.current_result.shape[:2]
        self.scale = min((cw - 24) / w, (ch - 24) / h, 1.0)
        self.disp_w = max(1, int(w * self.scale))
        self.disp_h = max(1, int(h * self.scale))
        self.offset_x = (cw - self.disp_w) // 2
        self.offset_y = (ch - self.disp_h) // 2

        disp_rgb = cv2.cvtColor(self.current_result, cv2.COLOR_BGR2RGB)
        pil_preview = Image.fromarray(disp_rgb).resize((self.disp_w, self.disp_h), Image.Resampling.LANCZOS)
        self.tk_img = ImageTk.PhotoImage(pil_preview)
        self.canvas.delete("all")
        self.canvas.create_image(self.offset_x, self.offset_y, anchor=tk.NW, image=self.tk_img)

    def show_before(self):
        if self.orig_img is None:
            return
        disp_rgb = cv2.cvtColor(self.orig_img, cv2.COLOR_BGR2RGB)
        pil_preview = Image.fromarray(disp_rgb).resize((self.disp_w, self.disp_h), Image.Resampling.LANCZOS)
        self.tk_img = ImageTk.PhotoImage(pil_preview)
        self.canvas.delete("all")
        self.canvas.create_image(self.offset_x, self.offset_y, anchor=tk.NW, image=self.tk_img)

    # --- Mouse Handlers ---
    def _on_press(self, event):
        if self.current_result is None or self.is_processing:
            return
        x, y = self._clamp_to_image(event.x, event.y)
        if self.mode == "crop":
            self.crop_start = (x, y)
            self.canvas.delete("crop_box")
            return
        self.last_x, self.last_y = x, y
        self._paint_point(x, y)
        self._update_cursor_ring(event)

    def _on_drag(self, event):
        if self.current_result is None or self.is_processing:
            return
        x, y = self._clamp_to_image(event.x, event.y)
        if self.mode == "crop" and self.crop_start:
            x0, y0 = self.crop_start
            x1, y1 = x, y
            target_dim = self._get_target_dimensions()
            if target_dim:
                tw, th = target_dim
                ratio = tw / th
                dx = x1 - x0
                dy = y1 - y0
                if abs(dx) >= abs(dy) * ratio:
                    y1 = y0 + (abs(dx) / ratio) * (1 if dy >= 0 else -1)
                else:
                    x1 = x0 + (abs(dy) * ratio) * (1 if dx >= 0 else -1)
                x1, y1 = self._clamp_to_image(x1, y1)

            self.canvas.delete("crop_box")
            self.canvas.create_rectangle(
                x0, y0, x1, y1,
                outline=GOLD_LIGHT, width=2, dash=(6, 4), tags="crop_box"
            )
            self.crop_box_canvas = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            return

        if self.last_x is None:
            return
        self.canvas.create_line(
            self.last_x, self.last_y, x, y,
            fill=GOLD, width=self.brush_size, capstyle=tk.ROUND, smooth=True
        )
        ox1 = int((self.last_x - self.offset_x) / self.scale)
        oy1 = int((self.last_y - self.offset_y) / self.scale)
        ox2 = int((x - self.offset_x) / self.scale)
        oy2 = int((y - self.offset_y) / self.scale)
        ob = max(1, int(self.brush_size / self.scale))
        cv2.line(self.mask, (ox1, oy1), (ox2, oy2), 255, ob)
        self.last_x, self.last_y = x, y
        self._update_cursor_ring(event)

    def _on_release(self, event):
        if self.mode == "crop":
            self.crop_start = None
            return
        self.last_x, self.last_y = None, None

    def _paint_point(self, x, y):
        r = self.brush_size // 2
        self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=GOLD, outline="")
        ox = int((x - self.offset_x) / self.scale)
        oy = int((y - self.offset_y) / self.scale)
        orad = max(1, int(r / self.scale))
        cv2.circle(self.mask, (ox, oy), orad, 255, -1)

    # --- Crop Tool ---
    def toggle_crop_mode(self):
        if self.current_result is None:
            return
        if self.mode == "crop":
            self.cancel_crop()
            return
        self.mode = "crop"
        self.crop_box_canvas = None
        self.canvas.configure(cursor="crosshair")
        self.canvas.delete("cursor_ring")
        self.btn_crop.configure(fg_color=GOLD, text_color="#0a0a0c")
        self.btn_apply_crop.pack(side=tk.LEFT, padx=4, after=self.btn_crop)
        self.btn_cancel_crop.pack(side=tk.LEFT, padx=2, after=self.btn_apply_crop)
        self.set_status("Crop Mode: Drag a box on the photo, then click 'Apply Crop'")

    def apply_crop(self):
        if self.current_result is None or not self.crop_box_canvas:
            self.show_toast("Pehle photo par crop box drag karein!", "#b45309")
            return
        cx1, cy1, cx2, cy2 = self.crop_box_canvas
        h, w = self.current_result.shape[:2]
        x1 = max(0, int((cx1 - self.offset_x) / self.scale))
        y1 = max(0, int((cy1 - self.offset_y) / self.scale))
        x2 = min(w, int((cx2 - self.offset_x) / self.scale))
        y2 = min(h, int((cy2 - self.offset_y) / self.scale))
        if x2 - x1 < 20 or y2 - y1 < 20:
            self.show_toast("Crop area bahut chhota hai!", "#b45309")
            return

        self.history.append(self.current_result.copy())
        cropped = self.current_result[y1:y2, x1:x2].copy()

        target_dim = self._get_target_dimensions()
        if target_dim:
            tw, th = target_dim
            cropped = cv2.resize(cropped, (tw, th), interpolation=cv2.INTER_LANCZOS4)

        self.current_result = cropped
        nh, nw = self.current_result.shape[:2]
        self.mask = np.zeros((nh, nw), dtype=np.uint8)
        self.cancel_crop()
        self._refresh_info_badge()
        self.render_canvas()
        self.update_estimate_async()
        self.show_toast(f"Cropped & resized to {nw}×{nh} px")

    def cancel_crop(self):
        self.mode = "brush"
        self.crop_box_canvas = None
        self.canvas.delete("crop_box")
        self.canvas.configure(cursor="none" if self.current_result is not None else "arrow")
        self.btn_crop.configure(fg_color=BG_INPUT, text_color=TEXT_MAIN)
        self.btn_apply_crop.pack_forget()
        self.btn_cancel_crop.pack_forget()

    # --- AI Inpainting ---
    def run_ai_threaded(self):
        if self.is_processing or self.current_result is None:
            return
        if self.mode == "crop":
            self.show_toast("Pehle Crop Apply/Cancel karein!", "#b45309")
            return
        if not np.any(self.mask > 0):
            self.set_status("Select an area with the brush first.")
            return
        if self.simple_lama is None:
            self.show_toast("AI Engine loading, please wait...", "#b45309")
            return

        self.is_processing = True
        self.btn_erase.configure(state="disabled", text="Erasing...")
        self.set_status("AI Neural Inpainting in progress...")
        threading.Thread(target=self._process_inpaint, daemon=True).start()

    def _process_inpaint(self):
        try:
            self.history.append(self.current_result.copy())
            h, w = self.current_result.shape[:2]

            ys, xs = np.where(self.mask > 0)
            pad = 160
            x1 = max(0, int(xs.min()) - pad)
            y1 = max(0, int(ys.min()) - pad)
            x2 = min(w, int(xs.max()) + pad)
            y2 = min(h, int(ys.max()) + pad)

            crop_bgr = self.current_result[y1:y2, x1:x2]
            crop_mask = self.mask[y1:y2, x1:x2]

            crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
            result_pil = self.simple_lama(Image.fromarray(crop_rgb), Image.fromarray(crop_mask))
            clean_crop_bgr = cv2.cvtColor(np.array(result_pil), cv2.COLOR_RGB2BGR)

            if clean_crop_bgr.shape[:2] != crop_bgr.shape[:2]:
                clean_crop_bgr = cv2.resize(clean_crop_bgr, (x2 - x1, y2 - y1), interpolation=cv2.INTER_LANCZOS4)

            self.current_result[y1:y2, x1:x2] = clean_crop_bgr
            self.mask = np.zeros((h, w), dtype=np.uint8)
            self.after(0, self._finish_inpaint)
        except Exception as e:
            self.after(0, lambda: self._fail_inpaint(str(e)))

    def _finish_inpaint(self):
        self.is_processing = False
        self.btn_erase.configure(state="normal", text="Erase Object")
        self.render_canvas()
        self.update_estimate_async()
        self.show_toast("Object removed cleanly!", "#92741c")
        self.set_status("Object removed  •  Check Size / Dimension or click Save")

    def _fail_inpaint(self, msg):
        self.is_processing = False
        self.btn_erase.configure(state="normal", text="Erase Object")
        messagebox.showerror("Processing Error", msg)

    def undo(self):
        if not self.history or self.is_processing:
            return
        self.current_result = self.history.pop()
        h, w = self.current_result.shape[:2]
        self.mask = np.zeros((h, w), dtype=np.uint8)
        self._refresh_info_badge()
        self.render_canvas()
        self.update_estimate_async()
        self.set_status("Reverted last action")

    # --- Size Estimate & Save ---
    def update_estimate_async(self):
        if self.current_result is None:
            return
        size_range = self._get_size_range()
        ext = os.path.splitext(self.image_path)[1] if self.image_path else ".jpg"
        img_copy = self.current_result.copy()
        self.est_label.configure(text="Est.: ...")

        def worker():
            data, ow, oh, q, _ = compress_to_range(img_copy, size_range, ext)
            res_tag = "4K" if max(ow, oh) >= 3840 else f"{ow}×{oh}"
            txt = f"Est.: ~{format_bytes(len(data))} ({res_tag} • Q{q}%)"
            self.after(0, lambda: self.est_label.configure(text=txt))

        threading.Thread(target=worker, daemon=True).start()

    def _flash_saved_button(self):
        self.btn_save.configure(text="✓ Saved!", fg_color=GREEN_OK, text_color="#ffffff", border_color=GREEN_OK)
        if self.save_btn_after_id:
            self.after_cancel(self.save_btn_after_id)
        self.save_btn_after_id = self.after(
            2000,
            lambda: self.btn_save.configure(text="Save", fg_color=BG_INPUT, text_color=GOLD_LIGHT, border_color=GOLD)
        )

    def save_overwrite(self):
        if self.current_result is None or not self.image_path:
            return
        size_range = self._get_size_range()
        ext = os.path.splitext(self.image_path)[1] or ".jpg"
        data, ow, oh, q, _ = compress_to_range(self.current_result, size_range, ext)
        with open(self.image_path, "wb") as f:
            f.write(data)
        self.orig_file_size = len(data)
        self._refresh_info_badge()
        self._flash_saved_button()
        self.show_toast(f"✓ Saved! ({format_bytes(len(data))} • {ow}×{oh})")
        self.set_status(f"Saved: {self.image_path}  ({format_bytes(len(data))})")

    def save_as(self):
        if self.current_result is None:
            return
        base_name = os.path.splitext(os.path.basename(self.image_path))[0] if self.image_path else "edited_photo"
        size_range = self._get_size_range()
        default_ext = ".jpg" if size_range is not None else ".png"
        save_path = filedialog.asksaveasfilename(
            title="Export Image — Gy Studio",
            initialfile=f"{base_name}_ready{default_ext}",
            defaultextension=default_ext,
            filetypes=[("JPEG Image", "*.jpg"), ("PNG Lossless", "*.png"), ("WEBP Image", "*.webp")]
        )
        if not save_path:
            return
        ext = os.path.splitext(save_path)[1] or default_ext
        data, ow, oh, q, _ = compress_to_range(self.current_result, size_range, ext)
        with open(save_path, "wb") as f:
            f.write(data)
        self.show_toast(f"✓ Exported! ({format_bytes(len(data))} • {ow}×{oh})")
        self.set_status(f"Exported: {save_path}  ({format_bytes(len(data))})")