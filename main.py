import sys
import os
import ctypes
import traceback
import tkinter as tk
from tkinter import messagebox

# Taskbar Logo Fix (Python icon hata kar apna custom app logo)
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GyDev.GyStudio.AllInOne.1")
except Exception:
    pass

# High-DPI Sharp Rendering
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from PIL import Image, ImageTk
import customtkinter as ctk

from modules.image_studio import ImageStudioFrame

from modules.pdf_studio import PDFStudioFrame

from modules.video_studio import VideoStudioFrame

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


class GyStudioApp(ctk.CTk):
    def __init__(self, initial_file=None):
        super().__init__()
        self.title("Gy Studio — All-in-One Media Suite")
        self.geometry("1180x720")
        self.minsize(720, 480)
        self.configure(fg_color="#0a0a0c")

        if getattr(sys, "frozen", False):
            self.base_dir = sys._MEIPASS
        else:
            self.base_dir = os.path.dirname(os.path.abspath(__file__))

        self.logo_path = os.path.join(self.base_dir, "assets", "logo.png")
        self.icon_path = os.path.join(self.base_dir, "assets", "gy_icon_hd.ico")

        if os.path.exists(self.icon_path):
            self.iconbitmap(self.icon_path)
        self._apply_window_and_taskbar_icon()

        # Footer Statusbar
        self.footer = ctk.CTkFrame(self, height=28, corner_radius=0, fg_color="#121215")
        self.footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_lbl = ctk.CTkLabel(
            self.footer, text="Initializing Gy Studio...",
            font=ctk.CTkFont(size=12), text_color="#d4af37"
        )
        self.status_lbl.pack(side=tk.LEFT, padx=14)
        self.hint_lbl = ctk.CTkLabel(
            self.footer, text="Space = Erase  |  Mouse Wheel = Brush Size  |  Ctrl+Z = Undo",
            font=ctk.CTkFont(size=11), text_color="#787882"
        )
        self.hint_lbl.pack(side=tk.RIGHT, padx=14)
        # Sidebar (slightly slimmer so window shrinks smoothly)
        self.sidebar = ctk.CTkFrame(
            self, width=164, corner_radius=0,
            fg_color="#101013", border_width=1, border_color="#2f2a18"
        )
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)

        # Content Area
        self.content = ctk.CTkFrame(self, fg_color="#0a0a0c", corner_radius=0)
        self.content.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        self._build_sidebar()

        self.frames = {}
        self.frames["photo"] = ImageStudioFrame(self.content, set_status_cb=self.set_status, initial_image_path=initial_file)
        self.frames["pdf"] = PDFStudioFrame(self.content, set_status_cb=self.set_status)
        self.frames["video"] = VideoStudioFrame(self.content, set_status_cb=self.set_status)

        self.switch_tab("photo")

        # Keyboard shortcuts
        self.bind(
            "<space>",
            lambda e: self.frames["photo"].run_ai_threaded()
            if self.active_tab == "photo"
            else (self.frames["video"].toggle_play() if self.active_tab == "video" else None)
        )
        self.bind("<Control-o>", lambda e: self.frames["photo"].open_dialog() if self.active_tab == "photo" else None)
        self.bind("<Control-z>", lambda e: self.frames["photo"].undo() if self.active_tab == "photo" else None)
        self.bind("<Control-s>", lambda e: self.frames["photo"].save_overwrite() if self.active_tab == "photo" else None)
        self.bind("<Control-S>", lambda e: self.frames["photo"].save_as() if self.active_tab == "photo" else None)

    def _apply_window_and_taskbar_icon(self):
        if not os.path.exists(self.icon_path):
            return
        try:
            self.iconbitmap(self.icon_path)
        except Exception:
            pass

        # Windows taskbar par blur hatane ke liye native high-res icons set karein
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080

            hicon_big = ctypes.windll.user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            hicon_small = ctypes.windll.user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 24, 24, LR_LOADFROMFILE)

            if hicon_big:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 1, hicon_big)   # ICON_BIG (Taskbar / Alt+Tab)
            if hicon_small:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 0, hicon_small) # ICON_SMALL (Title bar)
        except Exception:
            pass

    def _build_sidebar(self):
        if os.path.exists(self.logo_path):
            logo_pil = Image.open(self.logo_path).convert("RGBA").resize((52, 52), Image.Resampling.LANCZOS)
            self.side_logo = ctk.CTkImage(light_image=logo_pil, dark_image=logo_pil, size=(52, 52))
            ctk.CTkLabel(self.sidebar, image=self.side_logo, text="").pack(pady=(18, 6))

        ctk.CTkLabel(
            self.sidebar, text="Gy Studio",
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"), text_color="#f4f4f6"
        ).pack()
        ctk.CTkLabel(
            self.sidebar, text="All-in-One Suite",
            font=ctk.CTkFont(size=11), text_color="#d4af37"
        ).pack(pady=(0, 20))

        self.nav_buttons = {}
        items = [("photo", "Photo Studio"), ("pdf", "PDF Studio"), ("video", "Video Studio")]
        for key, label in items:
            btn = ctk.CTkButton(
                self.sidebar, text=label, width=138, height=38, corner_radius=9,
                anchor="w", fg_color="transparent", hover_color="#242014",
                text_color="#d4d4dc", font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda k=key: self.switch_tab(k)
            )
            btn.pack(padx=12, pady=4)
            self.nav_buttons[key] = btn

    def _make_coming_soon_frame(self, title: str, subtitle: str):
        frame = ctk.CTkFrame(self.content, fg_color="#0a0a0c", corner_radius=0)
        card = ctk.CTkFrame(
            frame, width=440, height=180,
            fg_color="#121215", corner_radius=16, border_width=1, border_color="#2f2a18"
        )
        card.place(relx=0.5, rely=0.5, anchor=tk.CENTER)
        card.pack_propagate(False)
        ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=22, weight="bold"), text_color="#f5d76e").pack(pady=(42, 10))
        ctk.CTkLabel(card, text=subtitle, font=ctk.CTkFont(size=12), text_color="#a3a3ad", justify="center").pack()
        return frame

    def switch_tab(self, key: str):
        self.active_tab = key
        for f in self.frames.values():
            f.pack_forget()
        self.frames[key].pack(fill=tk.BOTH, expand=True)
        for k, btn in self.nav_buttons.items():
            if k == key:
                btn.configure(fg_color="#d4af37", text_color="#0a0a0c")
            else:
                btn.configure(fg_color="transparent", text_color="#d4d4dc")
        if key == "photo":
            self.status_lbl.configure(text="Photo Studio ready  |  Open an image to start")
        elif key == "pdf":
            self.status_lbl.configure(text="PDF Studio ready  |  Open a PDF to view or edit")
        else:
            self.status_lbl.configure(text="Video Studio ready")
        if hasattr(self, "hint_lbl"):
            if key == "photo":
                self.hint_lbl.configure(text="Space = Erase  |  Mouse Wheel = Brush Size  |  Ctrl+Z = Undo")
            elif key == "pdf":
                self.hint_lbl.configure(text="Wheel / Arrows = Scroll  |  Ctrl+Wheel = Zoom  |  Ctrl+Z = Undo  |  Ctrl+S = Save")
            else:
                self.hint_lbl.configure(text="Space = Play/Pause  |  Video Studio")

    def set_status(self, msg: str):
        self.status_lbl.configure(text=msg)


if __name__ == "__main__":
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("gystudio.media.suite")
    except Exception:
        pass

    initial = sys.argv[1] if len(sys.argv) > 1 else None
    app = GyStudioApp(initial_file=initial)
    app.mainloop()