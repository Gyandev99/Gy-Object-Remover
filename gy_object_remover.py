import sys
import os
import ctypes
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox

# High-DPI Sharp Rendering
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import cv2
import numpy as np
from PIL import Image, ImageTk
import customtkinter as ctk
from simple_lama_inpainting import SimpleLama

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


class GyObjectRemoverPro:
    def __init__(self, root, initial_image_path=None):
        self.root = root
        self.root.title("Gy Object Remover — Studio Edition")
        self.root.geometry("1280x820")
        self.root.minsize(960, 660)
        self.root.configure(fg_color="#0d0d11")

        # PyInstaller --onefile aur normal script dono ke liye sahi base path
        if getattr(sys, 'frozen', False):
            self.base_dir = sys._MEIPASS
        else:
            self.base_dir = os.path.dirname(os.path.abspath(__file__))

        self.logo_path = os.path.join(self.base_dir, "logo.png")
        self.icon_path = os.path.join(self.base_dir, "app_icon.ico")

        self.setup_app_icon()

        self.simple_lama = None
        self.image_path = None
        self.orig_img = None
        self.current_result = None
        self.history = []
        self.mask = None
        self.scale = 1.0
        self.brush_size = 24
        self.last_x, self.last_y = None, None
        self.is_processing = False

        self.build_ui()
        self.show_splash_overlay()

        # Background mein AI Model load karein
        threading.Thread(target=self.load_ai_engine, args=(initial_image_path,), daemon=True).start()

    def setup_app_icon(self):
        if os.path.exists(self.icon_path):
            try:
                self.root.iconbitmap(self.icon_path)
                return
            except Exception:
                pass
        if os.path.exists(self.logo_path):
            try:
                img = Image.open(self.logo_path).convert("RGBA")
                temp_ico = os.path.join(os.path.expanduser("~"), ".gy_temp_icon.ico")
                img.save(temp_ico, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32)])
                self.root.iconbitmap(temp_ico)
            except Exception:
                pass

    def build_ui(self):
        # --- Top Studio Header Bar ---
        self.header = ctk.CTkFrame(self.root, height=64, corner_radius=0, fg_color="#14141b", border_width=1, border_color="#232332")
        self.header.pack(side=tk.TOP, fill=tk.X)
        self.header.pack_propagate(False)

        # Brand Title + Mini Logo
        brand_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        brand_frame.pack(side=tk.LEFT, padx=18)

        if os.path.exists(self.logo_path):
            logo_pil = Image.open(self.logo_path).resize((38, 38), Image.Resampling.LANCZOS)
            self.header_logo = ctk.CTkImage(light_image=logo_pil, dark_image=logo_pil, size=(38, 38))
            ctk.CTkLabel(brand_frame, image=self.header_logo, text="").pack(side=tk.LEFT, padx=(0, 10))

        ctk.CTkLabel(
            brand_frame, text="Gy Object Remover",
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color="#ffffff"
        ).pack(side=tk.LEFT)

        # Center Action Controls
        controls_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        controls_frame.pack(side=tk.LEFT, padx=24)

        self.btn_open = ctk.CTkButton(
            controls_frame, text="Open Photo", width=110, height=36, corner_radius=8,
            fg_color="#22222e", hover_color="#2f2f40", text_color="#e4e4ec",
            font=ctk.CTkFont(size=13, weight="bold"), command=self.open_dialog
        )
        self.btn_open.pack(side=tk.LEFT, padx=5)

        # Brush Size Pill
        brush_box = ctk.CTkFrame(controls_frame, fg_color="#1b1b24", corner_radius=8, border_width=1, border_color="#2a2a3a")
        brush_box.pack(side=tk.LEFT, padx=8)

        ctk.CTkLabel(brush_box, text="Brush", font=ctk.CTkFont(size=12, weight="bold"), text_color="#a0a0b5").pack(side=tk.LEFT, padx=(10, 6))
        self.brush_slider = ctk.CTkSlider(
            brush_box, from_=6, to=90, width=120, height=16,
            button_color="#8b5cf6", button_hover_color="#a78bfa", progress_color="#7c3aed",
            command=self.on_brush_change
        )
        self.brush_slider.set(self.brush_size)
        self.brush_slider.pack(side=tk.LEFT, padx=(0, 10), pady=8)

        # Primary Neon Purple Erase Button
        self.btn_erase = ctk.CTkButton(
            controls_frame, text="Erase Object", width=135, height=36, corner_radius=8,
            fg_color="#7c3aed", hover_color="#6d28d9", text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"), command=self.run_ai_threaded
        )
        self.btn_erase.pack(side=tk.LEFT, padx=8)

        self.btn_undo = ctk.CTkButton(
            controls_frame, text="Undo", width=75, height=36, corner_radius=8,
            fg_color="#22222e", hover_color="#2f2f40", text_color="#d4d4dc",
            font=ctk.CTkFont(size=13), command=self.undo
        )
        self.btn_undo.pack(side=tk.LEFT, padx=4)

        self.btn_compare = ctk.CTkButton(
            controls_frame, text="Hold: Before", width=100, height=36, corner_radius=8,
            fg_color="#22222e", hover_color="#2f2f40", text_color="#d4d4dc",
            font=ctk.CTkFont(size=13)
        )
        self.btn_compare.pack(side=tk.LEFT, padx=4)
        self.btn_compare.bind("<ButtonPress-1>", lambda e: self.show_before())
        self.btn_compare.bind("<ButtonRelease-1>", lambda e: self.render_canvas())

        # Right Save Controls
        save_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        save_frame.pack(side=tk.RIGHT, padx=18)

        self.btn_save = ctk.CTkButton(
            save_frame, text="Save", width=85, height=36, corner_radius=8,
            fg_color="#22222e", hover_color="#2f2f40", text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"), command=self.save_overwrite
        )
        self.btn_save.pack(side=tk.LEFT, padx=5)

        self.btn_save_as = ctk.CTkButton(
            save_frame, text="Export / Save As", width=135, height=36, corner_radius=8,
            fg_color="#10b981", hover_color="#059669", text_color="#ffffff",
            font=ctk.CTkFont(size=13, weight="bold"), command=self.save_as
        )
        self.btn_save_as.pack(side=tk.LEFT, padx=5)

        # --- Main Workspace Canvas ---
        self.workspace = ctk.CTkFrame(self.root, fg_color="#0d0d11", corner_radius=0)
        self.workspace.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)

        self.canvas = tk.Canvas(
            self.workspace, bg="#13131a", highlightthickness=1,
            highlightbackground="#252535", cursor="none"
        )
        self.canvas.pack(expand=True)
        self.canvas.config(width=920, height=580)

        # Empty State Dropzone Card
        self.canvas.create_text(
            460, 275, text="Click 'Open Photo' or press Ctrl+O to load an image",
            fill="#8e8ea0", font=("Segoe UI", 15, "bold"), tags="placeholder"
        )
        self.canvas.create_text(
            460, 308, text="Supports JPG, PNG, WEBP  |  Full Original Resolution Export",
            fill="#565666", font=("Segoe UI", 11), tags="placeholder"
        )

        # Mouse & Shortcut Bindings
        self.canvas.bind("<Motion>", self.update_cursor_ring)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("cursor_ring"))
        self.canvas.bind("<ButtonPress-1>", self.start_draw)
        self.canvas.bind("<B1-Motion>", self.draw)
        self.canvas.bind("<ButtonRelease-1>", self.stop_draw)
        self.canvas.bind("<MouseWheel>", self.on_wheel_brush)

        self.root.bind("<space>", lambda e: self.run_ai_threaded())
        self.root.bind("<Control-o>", lambda e: self.open_dialog())
        self.root.bind("<Control-z>", lambda e: self.undo())
        self.root.bind("<Control-s>", lambda e: self.save_overwrite())
        self.root.bind("<Control-S>", lambda e: self.save_as())

        # --- Bottom Minimal Status Bar ---
        self.footer = ctk.CTkFrame(self.root, height=30, corner_radius=0, fg_color="#14141b")
        self.footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_label = ctk.CTkLabel(
            self.footer, text="Initializing Studio Engine...",
            font=ctk.CTkFont(size=12), text_color="#9898ad"
        )
        self.status_label.pack(side=tk.LEFT, padx=16)

        ctk.CTkLabel(
            self.footer, text="Shortcuts: Space = Erase  |  Mouse Wheel = Brush Size  |  Ctrl+Z = Undo",
            font=ctk.CTkFont(size=11), text_color="#646478"
        ).pack(side=tk.RIGHT, padx=16)

    def show_splash_overlay(self):
        self.splash = ctk.CTkFrame(
            self.root, width=380, height=360,
            fg_color="#0b0b0f", corner_radius=16, border_width=1, border_color="#7c3aed"
        )
        self.splash.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

        if os.path.exists(self.logo_path):
            sp_img = Image.open(self.logo_path).resize((210, 210), Image.Resampling.LANCZOS)
            self.sp_ctk_img = ctk.CTkImage(light_image=sp_img, dark_image=sp_img, size=(210, 210))
            ctk.CTkLabel(self.splash, image=self.sp_ctk_img, text="").pack(pady=(24, 10))
        else:
            ctk.CTkLabel(self.splash, text="Gy Object Remover", font=ctk.CTkFont(size=22, weight="bold")).pack(pady=(60, 20))

        self.splash_bar = ctk.CTkProgressBar(self.splash, width=260, height=6, progress_color="#8b5cf6")
        self.splash_bar.pack(pady=10)
        self.splash_bar.start()

        ctk.CTkLabel(self.splash, text="Loading AI Neural Engine...", font=ctk.CTkFont(size=12), text_color="#a0a0b8").pack(pady=4)

    def load_ai_engine(self, initial_image_path):
        try:
            self.simple_lama = SimpleLama()
            self.root.after(0, self.on_engine_ready, initial_image_path)
        except Exception as e:
            self.root.after(0, lambda: messagebox.showerror("Engine Error", str(e)))

    def on_engine_ready(self, initial_image_path):
        self.splash_bar.stop()
        self.splash.destroy()
        self.status_label.configure(text="Ready  |  Load a photo and paint over any watermark or object")
        if initial_image_path and os.path.isfile(initial_image_path):
            self.load_image(initial_image_path)

    def on_brush_change(self, val):
        self.brush_size = int(val)

    def on_wheel_brush(self, event):
        delta = 4 if event.delta > 0 else -4
        new_size = max(6, min(90, self.brush_size + delta))
        self.brush_size = new_size
        self.brush_slider.set(new_size)
        self.update_cursor_ring(event)

    def update_cursor_ring(self, event):
        self.canvas.delete("cursor_ring")
        r = self.brush_size // 2
        self.canvas.create_oval(
            event.x - r, event.y - r, event.x + r, event.y + r,
            outline="#a855f7", width=2, tags="cursor_ring"
        )

    def open_dialog(self):
        path = filedialog.askopenfilename(
            title="Open Image — Gy Object Remover",
            filetypes=[("Image Files", "*.jpg *.jpeg *.png *.webp *.bmp")]
        )
        if path:
            self.load_image(path)

    def load_image(self, path):
        img = cv2.imread(path)
        if img is None:
            messagebox.showerror("Error", f"Unable to open image:\n{path}")
            return
        self.image_path = path
        self.orig_img = img
        self.current_result = img.copy()
        self.history = []
        h, w = img.shape[:2]
        self.mask = np.zeros((h, w), dtype=np.uint8)
        self.root.title(f"Gy Object Remover — {os.path.basename(path)}")
        self.render_canvas()
        self.status_label.configure(text=f"{os.path.basename(path)}   •   {w} × {h} px   •   Paint over watermark & click Erase Object")

    def render_canvas(self):
        if self.current_result is None:
            return
        h, w = self.current_result.shape[:2]
        max_w, max_h = 1220, 670
        self.scale = min(max_w / w, max_h / h, 1.0)
        disp_w, disp_h = int(w * self.scale), int(h * self.scale)

        disp_rgb = cv2.cvtColor(self.current_result, cv2.COLOR_BGR2RGB)
        pil_preview = Image.fromarray(disp_rgb).resize((disp_w, disp_h), Image.Resampling.LANCZOS)

        self.tk_img = ImageTk.PhotoImage(pil_preview)
        self.canvas.config(width=disp_w, height=disp_h)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.tk_img)

    def show_before(self):
        if self.orig_img is None:
            return
        h, w = self.orig_img.shape[:2]
        disp_w, disp_h = int(w * self.scale), int(h * self.scale)
        disp_rgb = cv2.cvtColor(self.orig_img, cv2.COLOR_BGR2RGB)
        pil_preview = Image.fromarray(disp_rgb).resize((disp_w, disp_h), Image.Resampling.LANCZOS)
        self.tk_img = ImageTk.PhotoImage(pil_preview)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.tk_img)

    def start_draw(self, event):
        if self.current_result is None or self.is_processing:
            return
        self.last_x, self.last_y = event.x, event.y
        self.paint_point(event.x, event.y)
        self.update_cursor_ring(event)

    def draw(self, event):
        if self.current_result is None or self.last_x is None or self.is_processing:
            return
        self.canvas.create_line(
            self.last_x, self.last_y, event.x, event.y,
            fill="#9333ea", width=self.brush_size,
            capstyle=tk.ROUND, smooth=True
        )
        orig_x1, orig_y1 = int(self.last_x / self.scale), int(self.last_y / self.scale)
        orig_x2, orig_y2 = int(event.x / self.scale), int(event.y / self.scale)
        orig_brush = max(1, int(self.brush_size / self.scale))
        cv2.line(self.mask, (orig_x1, orig_y1), (orig_x2, orig_y2), 255, orig_brush)
        self.last_x, self.last_y = event.x, event.y
        self.update_cursor_ring(event)

    def paint_point(self, x, y):
        r = self.brush_size // 2
        self.canvas.create_oval(x - r, y - r, x + r, y + r, fill="#9333ea", outline="")
        orig_x, orig_y = int(x / self.scale), int(y / self.scale)
        orig_r = max(1, int(r / self.scale))
        cv2.circle(self.mask, (orig_x, orig_y), orig_r, 255, -1)

    def stop_draw(self, event):
        self.last_x, self.last_y = None, None

    def run_ai_threaded(self):
        if self.is_processing or self.current_result is None:
            return
        if not np.any(self.mask > 0):
            self.status_label.configure(text="Select an area with the brush first.")
            return

        self.is_processing = True
        self.btn_erase.configure(state="disabled", text="Erasing...")
        self.status_label.configure(text="AI Neural Inpainting in progress...")
        threading.Thread(target=self.process_inpaint, daemon=True).start()

    def process_inpaint(self):
        try:
            self.history.append(self.current_result.copy())
            h, w = self.current_result.shape[:2]

            # Smart ROI Cropping (5x-8x Speed Boost)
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
            self.root.after(0, self.finish_inpaint)
        except Exception as e:
            self.root.after(0, lambda: self.fail_inpaint(str(e)))

    def finish_inpaint(self):
        self.is_processing = False
        self.btn_erase.configure(state="normal", text="Erase Object")
        self.render_canvas()
        self.status_label.configure(text="Object removed cleanly  •  Click 'Export / Save As' to save")

    def fail_inpaint(self, msg):
        self.is_processing = False
        self.btn_erase.configure(state="normal", text="Erase Object")
        messagebox.showerror("Processing Error", msg)

    def undo(self):
        if not self.history or self.is_processing:
            return
        self.current_result = self.history.pop()
        h, w = self.current_result.shape[:2]
        self.mask = np.zeros((h, w), dtype=np.uint8)
        self.render_canvas()
        self.status_label.configure(text="Reverted last action")

    def save_overwrite(self):
        if self.current_result is None or not self.image_path:
            return
        cv2.imwrite(self.image_path, self.current_result)
        self.status_label.configure(text=f"Saved: {self.image_path}")

    def save_as(self):
        if self.current_result is None:
            return
        base_name = os.path.splitext(os.path.basename(self.image_path))[0] if self.image_path else "edited_photo"
        save_path = filedialog.asksaveasfilename(
            title="Export Image — Gy Object Remover",
            initialfile=f"{base_name}_clean.png",
            defaultextension=".png",
            filetypes=[("PNG Lossless", "*.png"), ("JPEG High Quality", "*.jpg"), ("WEBP", "*.webp")]
        )
        if save_path:
            cv2.imwrite(save_path, self.current_result)
            self.status_label.configure(text=f"Exported to: {save_path}")


if __name__ == "__main__":
    try:
        img_arg = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].strip() else None
        root = ctk.CTk()
        app = GyObjectRemoverPro(root, initial_image_path=img_arg)
        root.mainloop()
    except Exception:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("Fatal Error", traceback.format_exc())