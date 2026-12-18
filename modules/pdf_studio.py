import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

import fitz  # PyMuPDF
from PIL import Image, ImageTk
import customtkinter as ctk


# Black & Gold Theme Palette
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

ZOOM_STEPS = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]
PAGE_GAP = 14


def format_bytes(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{max(1, round(num_bytes / 1024))} KB"


class PDFStudioFrame(ctk.CTkFrame):
    def __init__(self, master, set_status_cb=None):
        super().__init__(master, fg_color=BG_DARK, corner_radius=0)
        self.set_status = set_status_cb or (lambda msg: None)

        self.doc = None
        self.pdf_path = None
        self.current_page = 0
        self.history = []  # Undo stack (bytes snapshots)
        self.max_history = 12

        # Zoom & continuous layout state
        self.zoom = 1.0
        self.fit_mode = True
        self.page_layout = []
        self.total_height = 0
        self.total_width = 0
        self.page_cache = {}
        self.canvas_items = {}
        self._render_after_id = None
        self._resize_after_id = None
        self.toast_after_id = None
        self.save_btn_after_id = None

        # Sidebar visibility
        self.panel_visible = True

        # Interaction modes: "scroll" | "edit_text" | "remove_area" | "add_text"
        self.mode = "scroll"
        self.drag_start = None
        self.sel_rect_id = None

        self._build_ui()

    def _build_ui(self):
        # Grid: col 0 = PDF Viewer, col 1 = Thin Toggle Strip, col 2 = Slim Tool Panel
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_columnconfigure(2, weight=0)

        # --- COL 0: Full-Height Continuous Scroll PDF Viewer ---
        self.viewer_frame = ctk.CTkFrame(self, fg_color=BG_DARK, corner_radius=0)
        self.viewer_frame.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)
        self.viewer_frame.grid_rowconfigure(0, weight=1)
        self.viewer_frame.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            self.viewer_frame, bg="#111114", highlightthickness=1,
            highlightbackground=BORDER_GOLD, takefocus=True
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")

        self.v_scroll = ctk.CTkScrollbar(
            self.viewer_frame, orientation="vertical",
            command=self._on_scrollbar_y, button_color=GOLD, button_hover_color=GOLD_LIGHT
        )
        self.v_scroll.grid(row=0, column=1, sticky="ns", padx=(2, 0))

        self.h_scroll = ctk.CTkScrollbar(
            self.viewer_frame, orientation="horizontal",
            command=self.canvas.xview, button_color="#3a3520", button_hover_color=GOLD
        )
        self.h_scroll.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        self.canvas.configure(yscrollcommand=self._on_yview_update, xscrollcommand=self.h_scroll.set)

        # Floating Toast Notification
        self.toast = ctk.CTkLabel(
            self.viewer_frame, text="", width=320, height=34, corner_radius=10,
            fg_color="#065f46", text_color="#ecfdf5",
            font=ctk.CTkFont(size=12, weight="bold")
        )

        # Canvas Events
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.canvas.bind("<Control-MouseWheel>", self._on_ctrl_mouse_wheel)
        self.canvas.bind("<Down>", lambda e: self._scroll_lines(3))
        self.canvas.bind("<Up>", lambda e: self._scroll_lines(-3))
        self.canvas.bind("<Next>", lambda e: self.canvas.yview_scroll(1, "pages"))
        self.canvas.bind("<Prior>", lambda e: self.canvas.yview_scroll(-1, "pages"))
        self.canvas.bind("<Control-z>", lambda e: self.undo())
        self.canvas.bind("<Control-s>", lambda e: self.save_overwrite())

        self._draw_placeholder()

        # --- COL 1: Thin Hide / Unhide Toggle Strip ---
        self.toggle_btn = ctk.CTkButton(
            self, text="▶", width=14, corner_radius=0,
            fg_color="#16161c", hover_color="#2a2515",
            text_color=GOLD_LIGHT, font=ctk.CTkFont(size=10, weight="bold"),
            command=self.toggle_panel
        )
        self.toggle_btn.grid(row=0, column=1, sticky="ns", pady=4)

        # --- COL 2: Slim Compact Right Tool Panel ---
        self.side = ctk.CTkFrame(
            self, width=168, fg_color=BG_PANEL, corner_radius=0,
            border_width=1, border_color=BORDER_GOLD
        )
        self.side.grid(row=0, column=2, sticky="ns", padx=(0, 4), pady=4)
        self.side.pack_propagate(False)

        self._build_sidebar_controls()

    def toggle_panel(self):
        self.panel_visible = not self.panel_visible
        if self.panel_visible:
            self.side.grid(row=0, column=2, sticky="ns", padx=(0, 4), pady=4)
            self.toggle_btn.configure(text="▶")
        else:
            self.side.grid_forget()
            self.toggle_btn.configure(text="◀")
        if self.doc is not None and self.fit_mode:
            self.after(60, lambda: self.rebuild_layout(keep_page=True))

    def _section_label(self, text: str):
        ctk.CTkLabel(
            self.side, text=text, anchor="w",
            font=ctk.CTkFont(size=10, weight="bold"), text_color=GOLD
        ).pack(fill=tk.X, padx=6, pady=(6, 1))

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
        # Compact Info Badge
        self.info_badge = ctk.CTkLabel(
            self.side, text="No PDF Loaded", fg_color=BG_INPUT, corner_radius=6,
            height=24, font=ctk.CTkFont(size=10, weight="bold"), text_color=GOLD_LIGHT
        )
        self.info_badge.pack(fill=tk.X, padx=6, pady=(6, 2))

        # FILE
        self._section_label("FILE")
        self._btn(self.side, "Open PDF", self.open_pdf, fg=GOLD, tc="#0a0a0c", hover=GOLD_HOVER, border=GOLD, h=28).pack(fill=tk.X, padx=6, pady=2)
        r = self._row()
        self._btn(r, "Img→PDF", self.images_to_pdf).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(r, "Merge", self.merge_pdfs).grid(row=0, column=1, sticky="ew", padx=(2, 0))
        self._btn(self.side, "Split / Extract", self.split_pdf).pack(fill=tk.X, padx=6, pady=2)

        # PAGE & ZOOM
        self._section_label("PAGE & ZOOM")
        nav_row = ctk.CTkFrame(self.side, fg_color="transparent")
        nav_row.pack(fill=tk.X, padx=6, pady=2)
        ctk.CTkButton(
            nav_row, text="▲", width=28, height=24, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=lambda: self.jump_to_page(self.current_page - 1)
        ).pack(side=tk.LEFT)
        self.page_entry_lbl = ctk.CTkLabel(
            nav_row, text="0 / 0", font=ctk.CTkFont(size=11, weight="bold"), text_color=GOLD_LIGHT
        )
        self.page_entry_lbl.pack(side=tk.LEFT, expand=True)
        ctk.CTkButton(
            nav_row, text="▼", width=28, height=24, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=lambda: self.jump_to_page(self.current_page + 1)
        ).pack(side=tk.RIGHT)

        z_row = ctk.CTkFrame(self.side, fg_color="transparent")
        z_row.pack(fill=tk.X, padx=6, pady=2)
        ctk.CTkButton(
            z_row, text="−", width=28, height=24, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=self.zoom_out
        ).pack(side=tk.LEFT)
        self.zoom_lbl = ctk.CTkLabel(
            z_row, text="100%", font=ctk.CTkFont(size=11, weight="bold"), text_color=TEXT_MAIN
        )
        self.zoom_lbl.pack(side=tk.LEFT, expand=True)
        ctk.CTkButton(
            z_row, text="+", width=28, height=24, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            command=self.zoom_in
        ).pack(side=tk.RIGHT)

        zp_row = ctk.CTkFrame(self.side, fg_color="transparent")
        zp_row.pack(fill=tk.X, padx=6, pady=2)
        for col in range(3):
            zp_row.grid_columnconfigure(col, weight=1)
        ctk.CTkButton(
            zp_row, text="Fit", width=32, height=23, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            font=ctk.CTkFont(size=10), command=self.zoom_fit
        ).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        ctk.CTkButton(
            zp_row, text="100%", width=32, height=23, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            font=ctk.CTkFont(size=10), command=lambda: self.set_exact_zoom(1.0)
        ).grid(row=0, column=1, sticky="ew", padx=2)
        ctk.CTkButton(
            zp_row, text="150%", width=32, height=23, fg_color=BG_INPUT,
            hover_color="#28261e", border_width=1, border_color=BORDER_GOLD,
            font=ctk.CTkFont(size=10), command=lambda: self.set_exact_zoom(1.5)
        ).grid(row=0, column=2, sticky="ew", padx=(2, 0))

        # PAGE EDIT
        self._section_label("PAGE EDIT")
        rot = self._row()
        self._btn(rot, "↺ Left", lambda: self.rotate_page(-90)).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(rot, "↻ Right", lambda: self.rotate_page(90)).grid(row=0, column=1, sticky="ew", padx=(2, 0))

        du = self._row()
        self.btn_undo = self._btn(du, "↩ Undo", self.undo)
        self.btn_undo.grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(du, "Delete Pg", self.delete_page, fg="#2a1414", tc="#fca5a5", hover=RED_HOVER, border=RED_BAD).grid(row=0, column=1, sticky="ew", padx=(2, 0))

        # OBJECT & TEXT
        self._section_label("OBJECT & TEXT")
        self.btn_mode_edit = self._btn(self.side, "Select & Edit Text", lambda: self.set_mode("edit_text"))
        self.btn_mode_edit.pack(fill=tk.X, padx=6, pady=2)
        self.btn_mode_remove = self._btn(self.side, "Remove Object", lambda: self.set_mode("remove_area"))
        self.btn_mode_remove.pack(fill=tk.X, padx=6, pady=2)
        self.btn_mode_add = self._btn(self.side, "+ Add Text", lambda: self.set_mode("add_text"))
        self.btn_mode_add.pack(fill=tk.X, padx=6, pady=2)

        t_row = self._row()
        self._btn(t_row, "Replace", self.replace_text).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(t_row, "Scroll", lambda: self.set_mode("scroll")).grid(row=0, column=1, sticky="ew", padx=(2, 0))

        # SAVE & EXPORT
        self._section_label("SAVE & EXPORT")
        self._btn(self.side, "Compress PDF", self.compress_pdf).pack(fill=tk.X, padx=6, pady=2)

        s_row = self._row(pady=(2, 6))
        self.btn_save = self._btn(s_row, "Save", self.save_overwrite, fg=BG_INPUT, tc=GOLD_LIGHT, border=GOLD, h=28)
        self.btn_save.grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self._btn(s_row, "Save As", self.save_as_pdf, fg=GREEN_OK, tc="#ffffff", hover="#059669", border=GREEN_OK, h=28).grid(row=0, column=1, sticky="ew", padx=(2, 0))

    # --- Clean Rounded Page Pill (Drawn Directly on Canvas — Zero Black Box) ---
    def _update_page_pill(self):
        self.canvas.delete("page_pill")
        if self.doc is None or len(self.doc) == 0:
            return
        cw = self.canvas.winfo_width()
        if cw < 80:
            return

        text = f"{self.current_page + 1} / {len(self.doc)}"
        pad_x = 12
        h = 24
        r = h // 2
        w = max(56, len(text) * 8 + pad_x * 2)

        x2 = self.canvas.canvasx(cw - 14)
        y1 = self.canvas.canvasy(12)
        x1 = x2 - w
        y2 = y1 + h

        pts = [
            x1 + r, y1,  x2 - r, y1,
            x2, y1,      x2, y1 + r,
            x2, y2 - r,  x2, y2,
            x2 - r, y2,  x1 + r, y2,
            x1, y2,      x1, y2 - r,
            x1, y1 + r,  x1, y1,
        ]
        self.canvas.create_polygon(
            pts, smooth=True, fill="#1d1b14", outline=GOLD, width=1, tags="page_pill"
        )
        self.canvas.create_text(
            (x1 + x2) / 2, (y1 + y2) / 2,
            text=text, fill=GOLD_LIGHT,
            font=("Segoe UI", 10, "bold"), tags="page_pill"
        )
        self.canvas.tag_raise("page_pill")

    # --- Undo Snapshot System ---
    def _push_undo(self):
        if self.doc is None:
            return
        try:
            snap = self.doc.tobytes(garbage=0, deflate=False)
            self.history.append((snap, self.current_page))
            if len(self.history) > self.max_history:
                self.history.pop(0)
        except Exception:
            pass

    def undo(self):
        if not self.history:
            self.show_toast("Undo ke liye koi action nahi hai!", "#b45309")
            return
        snap, pg = self.history.pop()
        try:
            if self.doc:
                self.doc.close()
            self.doc = fitz.open(stream=snap, filetype="pdf")
            self.current_page = min(pg, len(self.doc) - 1)
            self.rebuild_layout(keep_page=True)
            self.show_toast("↩ Undone last action", "#92741c")
            self.set_status("Reverted last PDF change")
        except Exception as e:
            messagebox.showerror("Undo Error", str(e))

    def _draw_placeholder(self):
        self.canvas.delete("all")
        self.update_idletasks()
        cx = max(240, self.canvas.winfo_width() // 2)
        cy = max(180, self.canvas.winfo_height() // 2)
        self.canvas.create_text(
            cx, cy - 14, text="Click 'Open PDF' on the right panel to begin",
            fill=GOLD_LIGHT, font=("Segoe UI", 14, "bold")
        )
        self.canvas.create_text(
            cx, cy + 16, text="Click '▶' to hide/unhide panel  •  Ctrl+Z = Undo  •  Ctrl+S = Save",
            fill=TEXT_MUTED, font=("Segoe UI", 11)
        )

    def show_toast(self, message: str, color: str = "#065f46"):
        self.toast.configure(text=message, fg_color=color)
        self.toast.place(relx=0.5, rely=0.94, anchor=tk.CENTER)
        if self.toast_after_id:
            self.after_cancel(self.toast_after_id)
        self.toast_after_id = self.after(2400, self.toast.place_forget)

    def _flash_saved_btn(self):
        self.btn_save.configure(text="✓ Saved", fg_color=GREEN_OK, text_color="#ffffff", border_color=GREEN_OK)
        if self.save_btn_after_id:
            self.after_cancel(self.save_btn_after_id)
        self.save_btn_after_id = self.after(
            2000,
            lambda: self.btn_save.configure(text="Save", fg_color=BG_INPUT, text_color=GOLD_LIGHT, border_color=GOLD)
        )

    # --- Modes ---
    def set_mode(self, new_mode: str):
        if new_mode != "scroll" and self.doc is None:
            self.show_toast("Pehle ek PDF open karein!", "#b45309")
            return
        self.mode = new_mode
        for b in (self.btn_mode_edit, self.btn_mode_remove, self.btn_mode_add):
            b.configure(fg_color=BG_INPUT, text_color=TEXT_MAIN)

        if new_mode == "edit_text":
            self.btn_mode_edit.configure(fg_color=GOLD, text_color="#0a0a0c")
            self.canvas.configure(cursor="crosshair")
            self.set_status("Edit Text: Jis text ko badalna hai uspe box drag karein")
        elif new_mode == "remove_area":
            self.btn_mode_remove.configure(fg_color=GOLD, text_color="#0a0a0c")
            self.canvas.configure(cursor="crosshair")
            self.set_status("Remove Object: Watermark/Logo/Text ke upar box drag karke hatayein")
        elif new_mode == "add_text":
            self.btn_mode_add.configure(fg_color=GOLD, text_color="#0a0a0c")
            self.canvas.configure(cursor="xterm")
            self.set_status("Add Text: PDF page par jahan likhna hai wahan click karein")
        else:
            self.canvas.configure(cursor="arrow")
            self.set_status("Scroll Mode active")

    # --- Layout & Lazy Continuous Rendering ---
    def _on_resize(self, event):
        if self.doc is None:
            self._draw_placeholder()
            return
        if self.fit_mode:
            if self._resize_after_id:
                self.after_cancel(self._resize_after_id)
            self._resize_after_id = self.after(150, lambda: self.rebuild_layout(keep_page=True))
        else:
            self._schedule_visible_render()
            self._update_page_pill()

    def rebuild_layout(self, keep_page: bool = False):
        if self.doc is None or len(self.doc) == 0:
            return
        target_page = self.current_page if keep_page else 0
        self.update_idletasks()
        cw = max(300, self.canvas.winfo_width())

        if self.fit_mode:
            first_rect = self.doc[0].rect
            self.zoom = max(0.3, min(3.0, (cw - 32) / max(1, first_rect.width)))

        self.page_cache.clear()
        self.canvas_items.clear()
        self.canvas.delete("all")
        self.page_layout = []

        y = PAGE_GAP
        max_w = cw
        for i in range(len(self.doc)):
            rect = self.doc[i].rect
            pw = max(1, int(rect.width * self.zoom))
            ph = max(1, int(rect.height * self.zoom))
            max_w = max(max_w, pw + 32)
            self.page_layout.append((i, y, pw, ph, 0))
            y += ph + PAGE_GAP

        self.total_width = max_w
        self.total_height = y

        updated = []
        for i, py, pw, ph, _ in self.page_layout:
            px = max(12, (self.total_width - pw) // 2)
            updated.append((i, py, pw, ph, px))
            self.canvas.create_rectangle(px, py, px + pw, py + ph, fill="#1a1a20", outline="#342e1b", width=1)
        self.page_layout = updated

        self.canvas.configure(scrollregion=(0, 0, self.total_width, self.total_height))
        if keep_page and target_page < len(self.page_layout):
            self.jump_to_page(target_page)
        else:
            self._render_visible_pages()
        self._refresh_badges()

    def _on_scrollbar_y(self, *args):
        self.canvas.yview(*args)
        self._update_current_page_from_view()
        self._schedule_visible_render()
        self._update_page_pill()

    def _on_yview_update(self, first, last):
        self.v_scroll.set(first, last)
        self._update_current_page_from_view()
        self._schedule_visible_render()
        self._update_page_pill()

    def _schedule_visible_render(self):
        if self._render_after_id:
            self.after_cancel(self._render_after_id)
        self._render_after_id = self.after(35, self._render_visible_pages)

    def _render_visible_pages(self):
        if self.doc is None or not self.page_layout:
            return
        y_top = self.canvas.canvasy(0)
        y_bot = self.canvas.canvasy(self.canvas.winfo_height())
        buffer_px = 450

        mat = fitz.Matrix(self.zoom, self.zoom)
        for i, py, pw, ph, px in self.page_layout:
            visible = (py + ph >= y_top - buffer_px) and (py <= y_bot + buffer_px)
            if visible and i not in self.page_cache:
                pix = self.doc[i].get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                tk_im = ImageTk.PhotoImage(img)
                self.page_cache[i] = tk_im
                self.canvas_items[i] = self.canvas.create_image(px, py, anchor=tk.NW, image=tk_im)
            elif not visible and i in self.page_cache and len(self.page_cache) > 14:
                self.canvas.delete(self.canvas_items.pop(i))
                del self.page_cache[i]
        self._update_page_pill()

    def _update_current_page_from_view(self):
        if not self.page_layout:
            return
        y_mid = self.canvas.canvasy(self.canvas.winfo_height() * 0.35)
        for i, py, pw, ph, _ in self.page_layout:
            if py <= y_mid <= py + ph + PAGE_GAP:
                if self.current_page != i:
                    self.current_page = i
                    self._refresh_badges()
                break

    def _refresh_badges(self):
        if self.doc is None:
            self.info_badge.configure(text="No PDF Loaded")
            self.page_entry_lbl.configure(text="0 / 0")
            self.zoom_lbl.configure(text="100%")
            self.canvas.delete("page_pill")
            return
        total = len(self.doc)
        size_txt = format_bytes(os.path.getsize(self.pdf_path)) if self.pdf_path and os.path.exists(self.pdf_path) else "Unsaved"
        self.info_badge.configure(text=f"{size_txt} • {total} pg")
        self.page_entry_lbl.configure(text=f"{self.current_page + 1} / {total}")
        self.zoom_lbl.configure(text=f"{int(round(self.zoom * 100))}%")
        self._update_page_pill()

    # --- Zoom (Exact Snapped Steps) ---
    def set_exact_zoom(self, z: float):
        if self.doc is None:
            return
        self.fit_mode = False
        self.zoom = max(0.3, min(3.5, z))
        self.rebuild_layout(keep_page=True)

    def zoom_in(self):
        if self.doc is None:
            return
        cur = round(self.zoom, 2)
        next_z = next((s for s in ZOOM_STEPS if s > cur + 0.02), ZOOM_STEPS[-1])
        self.set_exact_zoom(next_z)

    def zoom_out(self):
        if self.doc is None:
            return
        cur = round(self.zoom, 2)
        prev_z = next((s for s in reversed(ZOOM_STEPS) if s < cur - 0.02), ZOOM_STEPS[0])
        self.set_exact_zoom(prev_z)

    def zoom_fit(self):
        if self.doc is None:
            return
        self.fit_mode = True
        self.rebuild_layout(keep_page=True)

    def _on_ctrl_mouse_wheel(self, event):
        if event.delta > 0:
            self.zoom_in()
        else:
            self.zoom_out()
        return "break"

    def _on_mouse_wheel(self, event):
        if self.doc is None:
            return
        if event.state & 0x0004:
            return self._on_ctrl_mouse_wheel(event)
        lines = -3 if event.delta > 0 else 3
        self._scroll_lines(lines)
        return "break"

    def _scroll_lines(self, lines: int):
        self.canvas.yview_scroll(lines, "units")
        self._update_current_page_from_view()
        self._schedule_visible_render()
        self._update_page_pill()

    def jump_to_page(self, page_idx: int):
        if self.doc is None or not self.page_layout:
            return
        page_idx = max(0, min(len(self.doc) - 1, page_idx))
        self.current_page = page_idx
        _, py, _, _, _ = self.page_layout[page_idx]
        if self.total_height > 0:
            self.canvas.yview_moveto(max(0.0, (py - 8) / self.total_height))
        self._refresh_badges()
        self._render_visible_pages()

    # --- Canvas Mouse Actions ---
    def _find_page_at(self, cx: float, cy: float):
        for i, py, pw, ph, px in self.page_layout:
            if px <= cx <= px + pw and py <= cy <= py + ph:
                return i, px, py
        return None, 0, 0

    def _on_press(self, event):
        self.canvas.focus_set()
        if self.doc is None or self.mode == "scroll":
            return

        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)

        if self.mode == "add_text":
            idx, px, py = self._find_page_at(cx, cy)
            if idx is None:
                return
            text = simpledialog.askstring("Add Text", "Enter text to insert:", parent=self)
            if text:
                self._push_undo()
                pdf_x = (cx - px) / max(0.01, self.zoom)
                pdf_y = (cy - py) / max(0.01, self.zoom)
                self.doc[idx].insert_text(fitz.Point(pdf_x, pdf_y), text, fontsize=13, color=(0, 0, 0), overlay=True)
                self._invalidate_page(idx)
                self.show_toast("✓ Text added!")
            self.set_mode("scroll")
            return

        self.drag_start = (cx, cy)
        if self.sel_rect_id:
            self.canvas.delete(self.sel_rect_id)
            self.sel_rect_id = None

    def _on_drag(self, event):
        if self.doc is None or not self.drag_start or self.mode not in ("edit_text", "remove_area"):
            return
        cx = self.canvas.canvasx(event.x)
        cy = self.canvas.canvasy(event.y)
        x0, y0 = self.drag_start
        if self.sel_rect_id:
            self.canvas.delete(self.sel_rect_id)
        color = GOLD_LIGHT if self.mode == "edit_text" else RED_BAD
        self.sel_rect_id = self.canvas.create_rectangle(x0, y0, cx, cy, outline=color, width=2, dash=(5, 3))

    def _on_release(self, event):
        if self.doc is None or not self.drag_start or self.mode not in ("edit_text", "remove_area"):
            return
        x0, y0 = self.drag_start
        x1 = self.canvas.canvasx(event.x)
        y1 = self.canvas.canvasy(event.y)
        self.drag_start = None
        if self.sel_rect_id:
            self.canvas.delete(self.sel_rect_id)
            self.sel_rect_id = None

        lx, rx = min(x0, x1), max(x0, x1)
        ty, by = min(y0, y1), max(y0, y1)
        if rx - lx < 6 or by - ty < 6:
            return

        idx, px, py = self._find_page_at((lx + rx) / 2, (ty + by) / 2)
        if idx is None:
            return

        pdf_rect = fitz.Rect(
            max(0, (lx - px) / self.zoom),
            max(0, (ty - py) / self.zoom),
            max(0, (rx - px) / self.zoom),
            max(0, (by - py) / self.zoom),
        )
        page = self.doc[idx]

        if self.mode == "remove_area":
            self._push_undo()
            for a in list(page.annots() or []):
                if a.rect.intersects(pdf_rect):
                    page.delete_annot(a)
            page.add_redact_annot(pdf_rect, fill=(1, 1, 1))
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)
            self._invalidate_page(idx)
            self.show_toast("✓ Area/object removed! (Undo available)")
            return

        if self.mode == "edit_text":
            extracted = page.get_text("text", clip=pdf_rect).strip()
            new_text = simpledialog.askstring(
                "Edit Selected Text",
                "Change text below (ya blank chhodkar hata dein):",
                initialvalue=extracted,
                parent=self
            )
            if new_text is None:
                return
            self._push_undo()
            page.add_redact_annot(pdf_rect, fill=(1, 1, 1))
            page.apply_redactions()
            if new_text.strip():
                fs = max(7, min(18, pdf_rect.height * 0.65))
                page.insert_textbox(pdf_rect, new_text, fontsize=fs, color=(0, 0, 0), overlay=True)
            self._invalidate_page(idx)
            self.show_toast("✓ Text updated!")

    def _invalidate_page(self, idx: int):
        if idx in self.page_cache:
            self.canvas.delete(self.canvas_items.pop(idx))
            del self.page_cache[idx]
        self._render_visible_pages()

    # --- File Operations ---
    def open_pdf(self):
        path = filedialog.askopenfilename(title="Open PDF — Gy Studio", filetypes=[("PDF Files", "*.pdf")])
        if not path:
            return
        try:
            if self.doc:
                self.doc.close()
            self.doc = fitz.open(path)
            self.pdf_path = path
            self.history.clear()
            self.current_page = 0
            self.fit_mode = True
            self.rebuild_layout(keep_page=False)
            self.canvas.focus_set()
            self.set_status(f"PDF Loaded: {os.path.basename(path)} ({len(self.doc)} pages)")
        except Exception as e:
            messagebox.showerror("Open Error", f"PDF open nahi hui:\n{e}")

    def save_overwrite(self):
        if self.doc is None or len(self.doc) == 0:
            self.show_toast("Pehle koi PDF open karein!", "#b45309")
            return
        if not self.pdf_path:
            self.save_as_pdf()
            return
        try:
            data = self.doc.tobytes(garbage=4, deflate=True)
            self.doc.close()
            with open(self.pdf_path, "wb") as f:
                f.write(data)
            self.doc = fitz.open(self.pdf_path)
            self._flash_saved_btn()
            self._refresh_badges()
            self.show_toast(f"✓ Saved! ({format_bytes(len(data))})")
            self.set_status(f"Saved: {self.pdf_path}")
        except Exception as e:
            messagebox.showerror("Save Error", str(e))

    def save_as_pdf(self):
        if self.doc is None or len(self.doc) == 0:
            self.show_toast("Pehle koi PDF open ya create karein!", "#b45309")
            return
        base = os.path.splitext(os.path.basename(self.pdf_path))[0] if self.pdf_path else "document"
        out_path = filedialog.asksaveasfilename(
            title="Save PDF — Gy Studio",
            initialfile=f"{base}_edited.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Files", "*.pdf")]
        )
        if not out_path:
            return
        try:
            self.doc.save(out_path, garbage=4, deflate=True)
            size_str = format_bytes(os.path.getsize(out_path))
            self.show_toast(f"✓ Saved As! ({size_str})")
            self.set_status(f"Saved PDF: {out_path} ({size_str})")
        except Exception as e:
            messagebox.showerror("Save Error", str(e))

    def images_to_pdf(self):
        paths = filedialog.askopenfilenames(
            title="Select Images for PDF",
            filetypes=[("Image Files", "*.jpg *.jpeg *.png *.webp *.bmp")]
        )
        if not paths:
            return
        out_path = filedialog.asksaveasfilename(
            title="Save New PDF", initialfile="images_combined.pdf",
            defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")]
        )
        if not out_path:
            return
        try:
            imgs = [Image.open(p).convert("RGB") for p in paths]
            imgs[0].save(out_path, save_all=True, append_images=imgs[1:])
            for im in imgs:
                im.close()
            if self.doc:
                self.doc.close()
            self.doc = fitz.open(out_path)
            self.pdf_path = out_path
            self.history.clear()
            self.current_page = 0
            self.fit_mode = True
            self.rebuild_layout(keep_page=False)
            self.show_toast(f"✓ PDF Created! ({len(paths)} pages)")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def merge_pdfs(self):
        paths = filedialog.askopenfilenames(title="Select 2+ PDFs to Merge", filetypes=[("PDF Files", "*.pdf")])
        if not paths or len(paths) < 2:
            self.show_toast("Merge ke liye kam se kam 2 PDFs select karein!", "#b45309")
            return
        out_path = filedialog.asksaveasfilename(
            title="Save Merged PDF", initialfile="merged_output.pdf",
            defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")]
        )
        if not out_path:
            return
        try:
            merged = fitz.open()
            for p in paths:
                with fitz.open(p) as src:
                    merged.insert_pdf(src)
            merged.save(out_path, garbage=4, deflate=True)
            merged.close()
            if self.doc:
                self.doc.close()
            self.doc = fitz.open(out_path)
            self.pdf_path = out_path
            self.history.clear()
            self.current_page = 0
            self.fit_mode = True
            self.rebuild_layout(keep_page=False)
            self.show_toast(f"✓ Merged {len(paths)} PDFs!")
        except Exception as e:
            messagebox.showerror("Merge Error", str(e))

    def split_pdf(self):
        if self.doc is None:
            self.show_toast("Pehle ek PDF open karein!", "#b45309")
            return
        total = len(self.doc)
        rng = simpledialog.askstring("Split / Extract", f"Total pages: {total}\nRange (e.g. 1-3,5):", parent=self)
        if not rng:
            return
        try:
            selected = set()
            for part in rng.split(","):
                part = part.strip()
                if "-" in part:
                    a, b = part.split("-", 1)
                    for i in range(int(a), int(b) + 1):
                        if 1 <= i <= total:
                            selected.add(i - 1)
                elif part.isdigit() and 1 <= int(part) <= total:
                    selected.add(int(part) - 1)
            if not selected:
                self.show_toast("Valid range enter karein!", "#b45309")
                return
            out_path = filedialog.asksaveasfilename(
                title="Save Extracted PDF", initialfile="extracted_pages.pdf",
                defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")]
            )
            if not out_path:
                return
            out_doc = fitz.open()
            for idx in sorted(selected):
                out_doc.insert_pdf(self.doc, from_page=idx, to_page=idx)
            out_doc.save(out_path, garbage=4, deflate=True)
            out_doc.close()
            self.show_toast(f"✓ Extracted {len(selected)} page(s)!")
        except Exception as e:
            messagebox.showerror("Split Error", str(e))

    def rotate_page(self, delta: int):
        if self.doc is None:
            return
        self._push_undo()
        page = self.doc[self.current_page]
        page.set_rotation((page.rotation + delta) % 360)
        self.rebuild_layout(keep_page=True)
        direction = "Right 90°" if delta > 0 else "Left 90°"
        self.show_toast(f"Page rotated {direction}", "#92741c")

    def delete_page(self):
        if self.doc is None:
            return
        if len(self.doc) <= 1:
            self.show_toast("Aakhiri page delete nahi kar sakte!", "#b45309")
            return
        self._push_undo()
        self.doc.delete_page(self.current_page)
        if self.current_page >= len(self.doc):
            self.current_page = len(self.doc) - 1
        self.rebuild_layout(keep_page=True)
        self.show_toast("Page deleted (Undo available)", "#991b1b")

    def replace_text(self):
        if self.doc is None:
            self.show_toast("Pehle ek PDF open karein!", "#b45309")
            return
        old_text = simpledialog.askstring("Find & Replace", "Purana text likhein:", parent=self)
        if not old_text:
            return
        new_text = simpledialog.askstring("Find & Replace", f"'{old_text}' ki jagah naya text:", parent=self)
        if new_text is None:
            return
        self._push_undo()
        replaced = 0
        for page in self.doc:
            areas = page.search_for(old_text)
            for rect in areas:
                page.add_redact_annot(rect, fill=(1, 1, 1))
                replaced += 1
            if areas:
                page.apply_redactions()
                for rect in areas:
                    fs = max(7, min(18, rect.height * 0.78))
                    page.insert_text(fitz.Point(rect.x0, rect.y1 - 2), new_text, fontsize=fs, color=(0, 0, 0), overlay=True)
        if replaced:
            self.rebuild_layout(keep_page=True)
            self.show_toast(f"✓ Replaced {replaced} occurrence(s)!")
        else:
            self.history.pop()
            self.show_toast("Ye text PDF mein nahi mila.", "#b45309")

    def compress_pdf(self):
        if self.doc is None:
            self.show_toast("Pehle ek PDF open karein!", "#b45309")
            return
        base = os.path.splitext(os.path.basename(self.pdf_path))[0] if self.pdf_path else "document"
        out_path = filedialog.asksaveasfilename(
            title="Save Compressed PDF", initialfile=f"{base}_compressed.pdf",
            defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")]
        )
        if not out_path:
            return

        def worker():
            try:
                tmp_bytes = self.doc.tobytes(garbage=4, deflate=True, clean=True)
                with open(out_path, "wb") as f:
                    f.write(tmp_bytes)
                sz = format_bytes(len(tmp_bytes))
                self.after(0, lambda: self.show_toast(f"✓ Compressed! ({sz})"))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Compress Error", str(e)))

        self.set_status("Compressing PDF...")
        threading.Thread(target=worker, daemon=True).start()