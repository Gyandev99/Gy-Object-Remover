import os
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import cv2
import numpy as np
from PIL import Image, ImageTk
import customtkinter as ctk

try:
    import pygame
    pygame.mixer.init()
    HAS_AUDIO = True
except Exception:
    HAS_AUDIO = False

try:
    from simple_lama_inpainting import SimpleLama
    HAS_LAMA = True
except Exception:
    HAS_LAMA = False


# Black & Gold Theme Palette (Photo & PDF Studio matched)
BG_DARK = "#0a0a0c"
BG_PANEL = "#111115"
BG_INPUT = "#19191f"
BORDER_GOLD = "#2f2a18"
GOLD = "#d4af37"
GOLD_HOVER = "#b89428"
GOLD_LIGHT = "#f5d76e"
TEXT_MAIN = "#f4f4f6"
TEXT_MUTED = "#a3a3ad"
GREEN_OK = "#10b981"
RED_BAD = "#ef4444"
RED_HOVER = "#dc2626"


def format_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_bytes(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{max(1, round(num_bytes / 1024))} KB"


class VideoStudioFrame(ctk.CTkFrame):
    def __init__(self, master, set_status_cb=None):
        super().__init__(master, fg_color=BG_DARK, corner_radius=0)
        self.set_status = set_status_cb or (lambda msg: None)

        # Video state
        self.video_path = None
        self.cap = None
        self.total_frames = 0
        self.fps = 30.0
        self.vid_w = 0
        self.vid_h = 0
        self.cur_frame_idx = 0
        self.cur_frame_bgr = None
        self.is_playing = False
        self.play_after_id = None
        self.playback_speed = 1.0
        self._seek_updating = False
        self.play_start_wall = 0.0
        self.play_start_frame = 0

        # Audio state
        self.audio_temp_path = None
        self.audio_ready = False
        self.volume = 0.8
        self.is_muted = False

        # Display mapping
        self.scale = 1.0
        self.disp_w = 0
        self.disp_h = 0
        self.offset_x = 0
        self.offset_y = 0
        self.tk_img = None
        self._resize_after_id = None

        # Freehand Brush Mask state (Photo Studio jaisa)
        self.mask = None
        self.mask_history = []
        self.max_mask_history = 15
        self.brush_mode = False
        self.brush_size = 24
        self.last_x, self.last_y = None, None

        # Processing state
        self.is_processing = False
        self.cancel_flag = False
        self.simple_lama = None
        self.panel_visible = True
        self.toast_after_id = None

        self._build_ui()

    def _build_ui(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_columnconfigure(2, weight=0)

        # --- COL 0: Video Player & Compact Bottom Controls ---
        self.viewer_col = ctk.CTkFrame(self, fg_color=BG_DARK, corner_radius=0)
        self.viewer_col.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)
        self.viewer_col.grid_rowconfigure(0, weight=1)
        self.viewer_col.grid_rowconfigure(1, weight=0)
        self.viewer_col.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            self.viewer_col, bg="#0d0d10", highlightthickness=1,
            highlightbackground=BORDER_GOLD, takefocus=True
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")

        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("cursor_ring"))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        # Floating Toast
        self.toast = ctk.CTkLabel(
            self.viewer_col, text="", width=340, height=34, corner_radius=10,
            fg_color="#065f46", text_color="#ecfdf5",
            font=ctk.CTkFont(size=12, weight="bold")
        )

        # Bottom Playback Bar (Play, Frame Step, Time, Timeline, Volume, Speed)
        ctrl = ctk.CTkFrame(
            self.viewer_col, height=44, corner_radius=0,
            fg_color=BG_PANEL, border_width=1, border_color=BORDER_GOLD
        )
        ctrl.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        ctrl.pack_propagate(False)

        self.btn_play = ctk.CTkButton(
            ctrl, text="▶ Play", width=64, height=28, corner_radius=6,
            fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#0a0a0c",
            font=ctk.CTkFont(size=11, weight="bold"), command=self.toggle_play
        )
        self.btn_play.pack(side=tk.LEFT, padx=(6, 3), pady=7)

        ctk.CTkButton(
            ctrl, text="◀", width=26, height=28, corner_radius=6,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=lambda: self.step_frame(-1)
        ).pack(side=tk.LEFT, padx=1)
        ctk.CTkButton(
            ctrl, text="▶", width=26, height=28, corner_radius=6,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=lambda: self.step_frame(1)
        ).pack(side=tk.LEFT, padx=(1, 4))

        self.time_lbl = ctk.CTkLabel(
            ctrl, text="00:00 / 00:00", width=86,
            font=ctk.CTkFont(size=11, weight="bold"), text_color=GOLD_LIGHT
        )
        self.time_lbl.pack(side=tk.LEFT, padx=2)

        self.timeline = ctk.CTkSlider(
            ctrl, from_=0, to=100, height=16,
            button_color=GOLD, button_hover_color=GOLD_LIGHT, progress_color=GOLD,
            command=self._on_seek
        )
        self.timeline.set(0)
        self.timeline.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)

        self.btn_mute = ctk.CTkButton(
            ctrl, text="🔊", width=28, height=26, corner_radius=6,
            fg_color=BG_INPUT, hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            font=ctk.CTkFont(size=11), command=self.toggle_mute
        )
        self.btn_mute.pack(side=tk.LEFT, padx=(2, 2))

        self.vol_slider = ctk.CTkSlider(
            ctrl, from_=0, to=100, width=72, height=14,
            button_color=GOLD, button_hover_color=GOLD_LIGHT, progress_color=GOLD,
            command=self._on_volume_change
        )
        self.vol_slider.set(int(self.volume * 100))
        self.vol_slider.pack(side=tk.LEFT, padx=(0, 4))

        self.speed_var = ctk.StringVar(value="1.0x")
        self.speed_menu = ctk.CTkOptionMenu(
            ctrl, values=["0.5x", "1.0x", "1.5x", "2.0x"], variable=self.speed_var,
            width=60, height=26, corner_radius=6,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER,
            text_color=TEXT_MAIN, font=ctk.CTkFont(size=10), command=self._on_speed_change
        )
        self.speed_menu.pack(side=tk.RIGHT, padx=(2, 6))

        self.after(60, self._draw_placeholder)

        # --- COL 1: Thin Hide / Unhide Toggle Strip ---
        self.toggle_btn = ctk.CTkButton(
            self, text="▶", width=14, corner_radius=0,
            fg_color="#16161c", hover_color="#2a2515",
            text_color=GOLD_LIGHT, font=ctk.CTkFont(size=10, weight="bold"),
            command=self.toggle_panel
        )
        self.toggle_btn.grid(row=0, column=1, sticky="ns", pady=4)

        # --- COL 2: Slim Compact Right Tool Panel (168px fixed) ---
        self.side = ctk.CTkFrame(
            self, width=168, fg_color=BG_PANEL, corner_radius=0,
            border_width=1, border_color=BORDER_GOLD
        )
        self.side.grid(row=0, column=2, sticky="ns", padx=(0, 4), pady=4)
        self.side.pack_propagate(False)

        self._build_sidebar_controls()

    def _section_label(self, text: str):
        ctk.CTkLabel(
            self.side, text=text, anchor="w",
            font=ctk.CTkFont(size=10, weight="bold"), text_color=GOLD
        ).pack(fill=tk.X, padx=6, pady=(7, 1))

    def _row(self, pady=2):
        f = ctk.CTkFrame(self.side, fg_color="transparent")
        f.pack(fill=tk.X, padx=6, pady=pady)
        f.grid_columnconfigure(0, weight=1)
        f.grid_columnconfigure(1, weight=1)
        return f

    def _btn(self, parent, text: str, cmd, fg=BG_INPUT, tc=TEXT_MAIN, hover="#28261e", border=BORDER_GOLD, h=26, w=10):
        return ctk.CTkButton(
            parent, text=text, width=w, height=h, corner_radius=6,
            fg_color=fg, hover_color=hover, text_color=tc,
            border_width=1, border_color=border,
            font=ctk.CTkFont(size=11, weight="bold"), command=cmd
        )

    def _build_sidebar_controls(self):
        self.info_badge = ctk.CTkLabel(
            self.side, text="No Video Loaded", fg_color=BG_INPUT, corner_radius=6,
            height=24, font=ctk.CTkFont(size=10, weight="bold"), text_color=GOLD_LIGHT
        )
        self.info_badge.pack(fill=tk.X, padx=6, pady=(6, 2))

        self._section_label("FILE")
        self._btn(self.side, "Open Video", self.open_video, fg=GOLD, tc="#0a0a0c", hover=GOLD_HOVER, border=GOLD, h=28).pack(fill=tk.X, padx=6, pady=2)

        # Freehand Brush Controls (Photo Studio jaisa)
        self._section_label("BRUSH SELECT")
        self.btn_brush = self._btn(self.side, "Brush Tool (OFF)", self.toggle_brush_mode, h=28)
        self.btn_brush.pack(fill=tk.X, padx=6, pady=2)

        bs_row = ctk.CTkFrame(self.side, fg_color="transparent")
        bs_row.pack(fill=tk.X, padx=6, pady=2)
        self.brush_slider = ctk.CTkSlider(
            bs_row, from_=6, to=90, height=14,
            button_color=GOLD, button_hover_color=GOLD_LIGHT, progress_color=GOLD,
            command=self._on_brush_change
        )
        self.brush_slider.set(self.brush_size)
        self.brush_slider.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.brush_lbl = ctk.CTkLabel(
            bs_row, text=f"{self.brush_size}px", width=32,
            font=ctk.CTkFont(size=10, weight="bold"), text_color=GOLD_LIGHT
        )
        self.brush_lbl.pack(side=tk.RIGHT)

        b_row = self._row()
        self._btn(b_row, "↩ Undo", self.undo_mask).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(b_row, "Clear", self.clear_mask, fg="#2a1414", tc="#fca5a5", hover=RED_HOVER, border=RED_BAD).grid(row=0, column=1, sticky="ew", padx=(2, 0))

        self.mask_lbl = ctk.CTkLabel(
            self.side, text="Painted: None",
            font=ctk.CTkFont(size=10), text_color=TEXT_MUTED
        )
        self.mask_lbl.pack(fill=tk.X, padx=6, pady=(1, 2))

        self._section_label("REMOVE ENGINE")
        self.engine_var = ctk.StringVar(value="AI Quality (LaMa)" if HAS_LAMA else "Fast (OpenCV)")
        self.engine_menu = ctk.CTkOptionMenu(
            self.side,
            values=["Fast (OpenCV)", "AI Quality (LaMa)"] if HAS_LAMA else ["Fast (OpenCV)"],
            variable=self.engine_var, height=26, corner_radius=6,
            fg_color=BG_INPUT, button_color=GOLD, button_hover_color=GOLD_HOVER,
            text_color=TEXT_MAIN, font=ctk.CTkFont(size=11)
        )
        self.engine_menu.pack(fill=tk.X, padx=6, pady=2)

        self._section_label("EXPORT")
        self.btn_export = self._btn(
            self.side, "Remove & Save", self.start_export,
            fg=GREEN_OK, tc="#ffffff", hover="#059669", border=GREEN_OK, h=29
        )
        self.btn_export.pack(fill=tk.X, padx=6, pady=2)

        self.btn_cancel = self._btn(
            self.side, "Cancel Export", self.cancel_export,
            fg="#2a1414", tc="#fca5a5", hover=RED_HOVER, border=RED_BAD, h=26
        )
        self.btn_cancel.pack(fill=tk.X, padx=6, pady=2)
        self.btn_cancel.configure(state="disabled")

        self.progress_bar = ctk.CTkProgressBar(
            self.side, height=10, corner_radius=5,
            fg_color=BG_INPUT, progress_color=GOLD
        )
        self.progress_bar.set(0)
        self.progress_bar.pack(fill=tk.X, padx=6, pady=(6, 2))

        self.progress_lbl = ctk.CTkLabel(
            self.side, text="Ready", font=ctk.CTkFont(size=10), text_color=GOLD_LIGHT
        )
        self.progress_lbl.pack(fill=tk.X, padx=6, pady=(0, 4))

        has_ffmpeg = shutil.which("ffmpeg") is not None
        if HAS_AUDIO and has_ffmpeg:
            a_txt, a_col = "Audio: On (Pygame+FFmpeg)", GREEN_OK
        elif not HAS_AUDIO:
            a_txt, a_col = "Audio: pip install pygame", "#f59e0b"
        else:
            a_txt, a_col = "Audio: FFmpeg missing", "#f59e0b"

        ctk.CTkLabel(
            self.side, text=a_txt,
            font=ctk.CTkFont(size=9), text_color=a_col
        ).pack(side=tk.BOTTOM, pady=(0, 8))

    def toggle_panel(self):
        self.panel_visible = not self.panel_visible
        if self.panel_visible:
            self.side.grid(row=0, column=2, sticky="ns", padx=(0, 4), pady=4)
            self.toggle_btn.configure(text="▶")
        else:
            self.side.grid_forget()
            self.toggle_btn.configure(text="◀")
        self.after(60, self.render_frame)

    def show_toast(self, message: str, color: str = "#065f46"):
        self.toast.configure(text=message, fg_color=color)
        self.toast.place(relx=0.5, rely=0.86, anchor=tk.CENTER)
        if self.toast_after_id:
            self.after_cancel(self.toast_after_id)
        self.toast_after_id = self.after(2600, self.toast.place_forget)

    def _draw_placeholder(self):
        if self.cur_frame_bgr is not None:
            return
        self.canvas.delete("all")
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 50 or ch < 50:
            return
        cx, cy = cw // 2, ch // 2
        self.canvas.create_text(
            cx, cy - 14, text="Click 'Open Video' on the right panel to begin",
            fill=GOLD_LIGHT, font=("Segoe UI", 14, "bold")
        )
        self.canvas.create_text(
            cx, cy + 16, text="MP4 / MKV / MOV / AVI / WEBM  •  Brush Tool + Audio + Volume",
            fill=TEXT_MUTED, font=("Segoe UI", 11)
        )

    # --- Brush Controls ---
    def _on_brush_change(self, val):
        self.brush_size = int(val)
        self.brush_lbl.configure(text=f"{self.brush_size}px")

    def _on_wheel(self, event):
        if not self.brush_mode or self.cur_frame_bgr is None:
            return
        delta = 4 if event.delta > 0 else -4
        new_size = max(6, min(90, self.brush_size + delta))
        self.brush_size = new_size
        self.brush_slider.set(new_size)
        self.brush_lbl.configure(text=f"{new_size}px")
        self._update_cursor_ring(event)

    def _on_motion(self, event):
        if self.brush_mode and self.cur_frame_bgr is not None:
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

    def _clamp_to_video(self, x, y):
        x = max(self.offset_x, min(self.offset_x + self.disp_w, x))
        y = max(self.offset_y, min(self.offset_y + self.disp_h, y))
        return x, y

    def toggle_brush_mode(self):
        if self.cap is None:
            self.show_toast("Pehle ek video open karein!", "#b45309")
            return
        self.brush_mode = not self.brush_mode
        if self.brush_mode:
            self.pause()
            self.btn_brush.configure(text="Brush Tool (ON)", fg_color=GOLD, text_color="#0a0a0c")
            self.canvas.configure(cursor="none")
            self.set_status("Brush Mode ON: Watermark par brush chalayein  •  Wheel = Brush Size")
        else:
            self.btn_brush.configure(text="Brush Tool (OFF)", fg_color=BG_INPUT, text_color=TEXT_MAIN)
            self.canvas.configure(cursor="arrow")
            self.canvas.delete("cursor_ring")
            self.set_status("Brush Mode OFF")

    def _push_mask_undo(self):
        if self.mask is None:
            return
        self.mask_history.append(self.mask.copy())
        if len(self.mask_history) > self.max_mask_history:
            self.mask_history.pop(0)

    def undo_mask(self):
        if not self.mask_history:
            return
        self.mask = self.mask_history.pop()
        self._update_mask_label()
        self.render_frame()

    def clear_mask(self):
        if self.mask is None:
            return
        if np.any(self.mask > 0):
            self._push_mask_undo()
        self.mask.fill(0)
        self._update_mask_label()
        self.render_frame()

    def _update_mask_label(self):
        if self.mask is not None and np.any(self.mask > 0):
            pct = (np.count_nonzero(self.mask) / max(1, self.mask.size)) * 100.0
            self.mask_lbl.configure(text=f"Painted: {pct:.2f}% area", text_color=GOLD_LIGHT)
        else:
            self.mask_lbl.configure(text="Painted: None", text_color=TEXT_MUTED)

    def _on_press(self, event):
        self.canvas.focus_set()
        if not self.brush_mode or self.cur_frame_bgr is None or self.is_processing:
            return
        self._push_mask_undo()
        x, y = self._clamp_to_video(event.x, event.y)
        self.last_x, self.last_y = x, y
        self._paint_point(x, y)
        self._update_cursor_ring(event)

    def _on_drag(self, event):
        if not self.brush_mode or self.cur_frame_bgr is None or self.is_processing or self.last_x is None:
            return
        x, y = self._clamp_to_video(event.x, event.y)
        self.canvas.create_line(
            self.last_x, self.last_y, x, y,
            fill=GOLD, width=self.brush_size, capstyle=tk.ROUND, smooth=True
        )
        vx1 = int((self.last_x - self.offset_x) / max(0.01, self.scale))
        vy1 = int((self.last_y - self.offset_y) / max(0.01, self.scale))
        vx2 = int((x - self.offset_x) / max(0.01, self.scale))
        vy2 = int((y - self.offset_y) / max(0.01, self.scale))
        ob = max(1, int(self.brush_size / max(0.01, self.scale)))
        cv2.line(self.mask, (vx1, vy1), (vx2, vy2), 255, ob)
        self.last_x, self.last_y = x, y
        self._update_cursor_ring(event)

    def _on_release(self, event):
        if self.last_x is not None:
            self.last_x, self.last_y = None, None
            self._update_mask_label()
            self.render_frame()

    def _paint_point(self, x, y):
        r = self.brush_size // 2
        self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=GOLD, outline="")
        vx = int((x - self.offset_x) / max(0.01, self.scale))
        vy = int((y - self.offset_y) / max(0.01, self.scale))
        orad = max(1, int(r / max(0.01, self.scale)))
        cv2.circle(self.mask, (vx, vy), orad, 255, -1)

    # --- Volume Controls ---
    def _on_volume_change(self, val):
        self.volume = max(0.0, min(1.0, float(val) / 100.0))
        if self.volume > 0 and self.is_muted:
            self.is_muted = False
            self.btn_mute.configure(text="🔊")
        elif self.volume == 0:
            self.btn_mute.configure(text="🔇")
        if HAS_AUDIO:
            try:
                pygame.mixer.music.set_volume(0.0 if self.is_muted else self.volume)
            except Exception:
                pass

    def toggle_mute(self):
        self.is_muted = not self.is_muted
        self.btn_mute.configure(text="🔇" if self.is_muted else "🔊")
        if HAS_AUDIO:
            try:
                pygame.mixer.music.set_volume(0.0 if self.is_muted else self.volume)
            except Exception:
                pass

    # --- Audio Extraction for Preview Playback ---
    def _cleanup_audio(self):
        if HAS_AUDIO:
            try:
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
            except Exception:
                pass
        if self.audio_temp_path and os.path.exists(self.audio_temp_path):
            try:
                os.remove(self.audio_temp_path)
            except Exception:
                pass
        self.audio_temp_path = None
        self.audio_ready = False

    def _extract_audio_bg(self, video_path: str):
        if not HAS_AUDIO or not shutil.which("ffmpeg"):
            return
        try:
            fd, tmp_wav = tempfile.mkstemp(suffix=".mp3")
            os.close(fd)
            cmd = [
                "ffmpeg", "-y", "-i", video_path,
                "-vn", "-acodec", "libmp3lame", "-b:a", "128k",
                tmp_wav
            ]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if res.returncode == 0 and os.path.exists(tmp_wav) and os.path.getsize(tmp_wav) > 0:
                if self.video_path != video_path:
                    os.remove(tmp_wav)
                    return
                self.audio_temp_path = tmp_wav
                pygame.mixer.music.load(tmp_wav)
                pygame.mixer.music.set_volume(0.0 if self.is_muted else self.volume)
                self.audio_ready = True
                if self.is_playing:
                    start_sec = self.cur_frame_idx / max(1.0, self.fps)
                    pygame.mixer.music.play(start=start_sec)
            else:
                if os.path.exists(tmp_wav):
                    os.remove(tmp_wav)
        except Exception:
            pass

    # --- Open Video ---
    def open_video(self):
        if self.is_processing:
            self.show_toast("Export chal raha hai, pehle wait karein!", "#b45309")
            return
        path = filedialog.askopenfilename(
            title="Open Video — Gy Studio",
            filetypes=[("Video Files", "*.mp4 *.mkv *.mov *.avi *.webm *.flv *.m4v")]
        )
        if not path:
            return
        self.pause()
        self._cleanup_audio()

        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            messagebox.showerror("Open Error", f"Video open nahi hui:\n{path}")
            return

        if self.cap:
            self.cap.release()
        self.cap = cap
        self.video_path = path
        self.total_frames = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        fps_val = cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps_val if fps_val and fps_val > 1 else 30.0
        self.vid_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.vid_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.cur_frame_idx = 0

        self.mask = np.zeros((self.vid_h, self.vid_w), dtype=np.uint8)
        self.mask_history.clear()
        self._update_mask_label()

        self.timeline.configure(from_=0, to=max(1, self.total_frames - 1))
        self.timeline.set(0)

        sz = format_bytes(os.path.getsize(path)) if os.path.exists(path) else ""
        self.info_badge.configure(text=f"{self.vid_w}×{self.vid_h} • {sz}")
        self._read_and_render(0)
        self.set_status(f"Video Loaded: {os.path.basename(path)}  •  {self.vid_w}×{self.vid_h}  •  {self.fps:.1f} FPS")

        threading.Thread(target=self._extract_audio_bg, args=(path,), daemon=True).start()

    # --- Playback ---
    def _on_speed_change(self, val):
        try:
            self.playback_speed = float(val.replace("x", ""))
        except Exception:
            self.playback_speed = 1.0
        if self.is_playing:
            self.play_start_wall = time.time()
            self.play_start_frame = self.cur_frame_idx
            if HAS_AUDIO and self.audio_ready:
                if abs(self.playback_speed - 1.0) > 0.05:
                    pygame.mixer.music.pause()
                else:
                    pygame.mixer.music.play(start=self.cur_frame_idx / max(1.0, self.fps))

    def toggle_play(self):
        if self.cap is None:
            return
        if self.is_playing:
            self.pause()
        else:
            if self.cur_frame_idx >= self.total_frames - 1:
                self.cur_frame_idx = 0
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self.is_playing = True
            self.play_start_wall = time.time()
            self.play_start_frame = self.cur_frame_idx
            self.btn_play.configure(text="⏸ Pause")

            if HAS_AUDIO and self.audio_ready and abs(self.playback_speed - 1.0) <= 0.05:
                try:
                    start_sec = self.cur_frame_idx / max(1.0, self.fps)
                    pygame.mixer.music.set_volume(0.0 if self.is_muted else self.volume)
                    pygame.mixer.music.play(start=start_sec)
                except Exception:
                    pass
            self._play_loop()

    def pause(self):
        self.is_playing = False
        self.btn_play.configure(text="▶ Play")
        if self.play_after_id:
            self.after_cancel(self.play_after_id)
            self.play_after_id = None
        if HAS_AUDIO and self.audio_ready:
            try:
                pygame.mixer.music.pause()
            except Exception:
                pass

    def _play_loop(self):
        if not self.is_playing or self.cap is None:
            return

        elapsed = (time.time() - self.play_start_wall) * self.playback_speed
        target_frame = self.play_start_frame + int(elapsed * self.fps)

        if target_frame >= self.total_frames:
            self.pause()
            return

        if target_frame > self.cur_frame_idx:
            if target_frame - self.cur_frame_idx > 2:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
            ret, frame = self.cap.read()
            if not ret:
                self.pause()
                return
            self.cur_frame_idx = target_frame
            self.cur_frame_bgr = frame
            self.render_frame()
            self._update_time_ui()

        self.play_after_id = self.after(15, self._play_loop)

    def step_frame(self, delta: int):
        if self.cap is None:
            return
        self.pause()
        target = max(0, min(self.total_frames - 1, self.cur_frame_idx + delta))
        self._read_and_render(target)

    def _on_seek(self, val):
        if self.cap is None or self._seek_updating:
            return
        self.pause()
        target = max(0, min(self.total_frames - 1, int(round(val))))
        self._read_and_render(target)

    def _read_and_render(self, frame_idx: int):
        if self.cap is None:
            return
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = self.cap.read()
        if ret:
            self.cur_frame_idx = frame_idx
            self.cur_frame_bgr = frame
            self.render_frame()
            self._update_time_ui()

    def _update_time_ui(self):
        cur_sec = self.cur_frame_idx / max(1.0, self.fps)
        tot_sec = self.total_frames / max(1.0, self.fps)
        self.time_lbl.configure(text=f"{format_time(cur_sec)} / {format_time(tot_sec)}")
        self._seek_updating = True
        self.timeline.set(self.cur_frame_idx)
        self._seek_updating = False

    # --- Rendering (Frame + Semi-transparent Gold Mask Overlay) ---
    def _on_resize(self, event):
        if self.cur_frame_bgr is None:
            self._draw_placeholder()
            return
        if self._resize_after_id:
            self.after_cancel(self._resize_after_id)
        self._resize_after_id = self.after(80, self.render_frame)

    def render_frame(self):
        if self.cur_frame_bgr is None:
            return
        cw = max(200, self.canvas.winfo_width())
        ch = max(140, self.canvas.winfo_height())
        h, w = self.cur_frame_bgr.shape[:2]

        self.scale = min(cw / w, ch / h)
        self.disp_w = max(1, int(w * self.scale))
        self.disp_h = max(1, int(h * self.scale))
        self.offset_x = (cw - self.disp_w) // 2
        self.offset_y = (ch - self.disp_h) // 2

        rgb = cv2.cvtColor(self.cur_frame_bgr, cv2.COLOR_BGR2RGB)
        if self.mask is not None and np.any(self.mask > 0):
            overlay = np.zeros_like(rgb)
            overlay[self.mask > 0] = (212, 175, 55)  # Gold highlight
            mask_bool = self.mask > 0
            rgb = rgb.copy()
            rgb[mask_bool] = (rgb[mask_bool] * 0.45 + overlay[mask_bool] * 0.55).astype(np.uint8)

        resample = Image.Resampling.BICUBIC if self.is_playing else Image.Resampling.LANCZOS
        pil_im = Image.fromarray(rgb).resize((self.disp_w, self.disp_h), resample)
        self.tk_img = ImageTk.PhotoImage(pil_im)

        self.canvas.delete("all")
        self.canvas.create_image(self.offset_x, self.offset_y, anchor=tk.NW, image=self.tk_img)

    # --- Remove Watermark & Export ---
    def start_export(self):
        if self.is_processing:
            return
        if self.video_path is None or self.cap is None:
            self.show_toast("Pehle ek video open karein!", "#b45309")
            return
        if self.mask is None or not np.any(self.mask > 0):
            self.show_toast("Pehle 'Brush Tool' se watermark paint karein!", "#b45309")
            return

        base = os.path.splitext(os.path.basename(self.video_path))[0]
        out_path = filedialog.asksaveasfilename(
            title="Save Clean Video — Gy Studio",
            initialfile=f"{base}_clean.mp4",
            defaultextension=".mp4",
            filetypes=[("MP4 Video", "*.mp4")]
        )
        if not out_path:
            return

        self.pause()
        self.is_processing = True
        self.cancel_flag = False
        self.btn_export.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.progress_bar.set(0)
        self.progress_lbl.configure(text="Starting...")
        engine = self.engine_var.get()
        mask_copy = self.mask.copy()

        threading.Thread(
            target=self._process_video,
            args=(self.video_path, out_path, mask_copy, engine),
            daemon=True
        ).start()

    def cancel_export(self):
        if self.is_processing:
            self.cancel_flag = True
            self.progress_lbl.configure(text="Cancelling...")

    def _process_video(self, src_path, out_path, mask, engine):
        tmp_video = None
        cap = None
        writer = None
        try:
            use_lama = (engine == "AI Quality (LaMa)" and HAS_LAMA)
            if use_lama and self.simple_lama is None:
                self.after(0, lambda: self.progress_lbl.configure(text="Loading AI Model..."))
                self.simple_lama = SimpleLama()

            cap = cv2.VideoCapture(src_path)
            total = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

            if mask.shape[:2] != (h, w):
                mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)

            ys, xs = np.where(mask > 0)
            pad = 80
            rx1 = max(0, int(xs.min()) - pad)
            ry1 = max(0, int(ys.min()) - pad)
            rx2 = min(w, int(xs.max()) + pad)
            ry2 = min(h, int(ys.max()) + pad)
            roi_mask = mask[ry1:ry2, rx1:rx2]
            roi_mask_pil = Image.fromarray(roi_mask)

            has_ffmpeg = shutil.which("ffmpeg") is not None
            if has_ffmpeg:
                fd, tmp_video = tempfile.mkstemp(suffix=".mp4")
                os.close(fd)
                write_path = tmp_video
            else:
                write_path = out_path

            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(write_path, fourcc, fps, (w, h))
            if not writer.isOpened():
                raise RuntimeError("Video writer open nahi ho paya.")

            idx = 0
            while True:
                if self.cancel_flag:
                    break
                ret, frame = cap.read()
                if not ret:
                    break

                if use_lama:
                    roi_bgr = frame[ry1:ry2, rx1:rx2]
                    roi_rgb = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2RGB)
                    res_pil = self.simple_lama(Image.fromarray(roi_rgb), roi_mask_pil)
                    res_bgr = cv2.cvtColor(np.array(res_pil), cv2.COLOR_RGB2BGR)
                    if res_bgr.shape[:2] != roi_bgr.shape[:2]:
                        res_bgr = cv2.resize(res_bgr, (rx2 - rx1, ry2 - ry1), interpolation=cv2.INTER_LANCZOS4)
                    frame[ry1:ry2, rx1:rx2] = res_bgr
                else:
                    frame = cv2.inpaint(frame, mask, inpaintRadius=3, flags=cv2.INPAINT_NS)

                writer.write(frame)
                idx += 1
                if idx % 5 == 0 or idx == total:
                    pct = idx / total
                    self.after(0, lambda p=pct, c=idx, t=total: self._update_progress(p, f"{int(p*100)}% ({c}/{t})"))

            cap.release()
            writer.release()
            cap = None
            writer = None

            if self.cancel_flag:
                if tmp_video and os.path.exists(tmp_video):
                    os.remove(tmp_video)
                self.after(0, lambda: self._finish_export(False, "Cancelled"))
                return

            if has_ffmpeg and tmp_video:
                self.after(0, lambda: self.progress_lbl.configure(text="Merging audio..."))
                cmd = [
                    "ffmpeg", "-y",
                    "-i", tmp_video,
                    "-i", src_path,
                    "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                    "-c:a", "aac",
                    "-map", "0:v:0", "-map", "1:a?",
                    "-shortest", out_path
                ]
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if res.returncode != 0:
                    shutil.move(tmp_video, out_path)
                elif os.path.exists(tmp_video):
                    os.remove(tmp_video)

            self.after(0, lambda: self._finish_export(True, out_path))

        except Exception as e:
            self.after(0, lambda: self._finish_export(False, str(e)))
        finally:
            if cap:
                cap.release()
            if writer:
                writer.release()

    def _update_progress(self, val: float, label: str):
        self.progress_bar.set(min(1.0, max(0.0, val)))
        self.progress_lbl.configure(text=label)

    def _finish_export(self, success: bool, info: str):
        self.is_processing = False
        self.btn_export.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        if success:
            self.progress_bar.set(1.0)
            self.progress_lbl.configure(text="Done!")
            sz = format_bytes(os.path.getsize(info)) if os.path.exists(info) else ""
            self.show_toast(f"✓ Video Saved! ({sz})")
            self.set_status(f"Clean video saved: {info}")
        elif info == "Cancelled":
            self.progress_bar.set(0)
            self.progress_lbl.configure(text="Cancelled")
            self.show_toast("Export cancelled", "#b45309")
        else:
            self.progress_bar.set(0)
            self.progress_lbl.configure(text="Error")
            messagebox.showerror("Video Export Error", info)