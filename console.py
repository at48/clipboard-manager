# ==============================================
# Imports
# ==============================================
import os
import sys
import time
import ctypes
import threading
import re
import signal
import hashlib
import winsound
import shutil
from datetime import datetime
from pathlib import Path

import rich
from rich.console import Console

import pyperclip
import pystray
from PIL import Image, ImageDraw, ImageGrab
from pystray import MenuItem as Item

try:
    import tkinter as tk
    from tkinter import ttk, messagebox
    HAS_TK = True
except ImportError:
    HAS_TK = False

# ==============================================
# Paths & defaults
# ==============================================
SAVE_DIR = Path.home() / "Documents" / "ClipboardHistory"
SAVE_DIR.mkdir(parents=True, exist_ok=True)

LOG_FILE = SAVE_DIR / "clipboard_log.txt"
SETTINGS_FILE = SAVE_DIR / "settings.env"

DEFAULTS = {
    "BEEP": "true",
    "PAUSED": "false",
    "NOTIFY_ON_SAVE": "false",
}

POLL_INTERVAL = 0.8
MAX_NAME_CHARS = 40
MAX_PATH_LEN = 259

VIDEO_EXTENSIONS = {
    ".mp4", ".avi", ".mov", ".mkv", ".webm", ".wmv", ".flv",
    ".m4v", ".mpeg", ".mpg", ".3gp", ".ts", ".m2ts", ".vob",
}

user32 = ctypes.windll.user32

running = True
paused = False
beep_enabled = True
notify_on_save = False
last_sequence = user32.GetClipboardSequenceNumber()
icon = None
ui_window = None  # track open UI so we don't spawn duplicates

# Deduplication state
last_text: str | None = None
last_image_hash: str | None = None
last_file_signature: str | None = None

console = Console()

# ==============================================
# Settings (.env style)
# ==============================================

def _parse_bool(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def load_settings() -> dict:
    """Load settings.env; create with defaults if missing."""
    if not SETTINGS_FILE.exists():
        save_settings(DEFAULTS.copy())
        return DEFAULTS.copy()

    data = DEFAULTS.copy()
    try:
        for line in SETTINGS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip().upper()
            val = val.strip()
            if key in data:
                data[key] = val
    except OSError as e:
        console.print(f"[red]Could not read settings: {e}[/red]")
    return data


def save_settings(data: dict | None = None) -> None:
    """Write current preferences to settings.env."""
    if data is None:
        data = {
            "BEEP": "true" if beep_enabled else "false",
            "PAUSED": "true" if paused else "false",
            "NOTIFY_ON_SAVE": "true" if notify_on_save else "false",
        }
    lines = [
        "# Clipboard Manager settings",
        "# Edit these or change them in the UI (left-click the tray icon).",
        "# Values: true / false",
        "",
        f"BEEP={data.get('BEEP', 'true')}",
        f"PAUSED={data.get('PAUSED', 'false')}",
        f"NOTIFY_ON_SAVE={data.get('NOTIFY_ON_SAVE', 'false')}",
        "",
    ]
    try:
        SETTINGS_FILE.write_text("\n".join(lines), encoding="utf-8")
    except OSError as e:
        console.print(f"[red]Could not write settings: {e}[/red]")


def apply_settings(data: dict) -> None:
    global beep_enabled, paused, notify_on_save
    beep_enabled = _parse_bool(data.get("BEEP", "true"))
    paused = _parse_bool(data.get("PAUSED", "false"))
    notify_on_save = _parse_bool(data.get("NOTIFY_ON_SAVE", "false"))


def persist_runtime_settings() -> None:
    save_settings({
        "BEEP": "true" if beep_enabled else "false",
        "PAUSED": "true" if paused else "false",
        "NOTIFY_ON_SAVE": "true" if notify_on_save else "false",
    })


# ==============================================
# Helpers
# ==============================================

def async_beep(freq=1760, duration=150):
    if not beep_enabled:
        return
    threading.Thread(
        target=winsound.Beep,
        args=(freq, duration),
        daemon=True,
    ).start()


def notify_saved(kind: str, detail: str) -> None:
    if not notify_on_save or icon is None:
        return
    try:
        icon.notify(detail[:120], f"Saved {kind}")
    except Exception:
        pass


def timestamp(precise: bool = True) -> str:
    if precise:
        return datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    return datetime.now().strftime("%Y-%m-%d")


def log_timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def append_log(entry_type: str, details: str) -> None:
    line = f"[{log_timestamp()}] {entry_type}: {details}\n"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        console.print(f"[magenta][X][/magenta] Failed to write log: {e}", style="red")


def sanitize_filename(text: str, max_len: int = MAX_NAME_CHARS) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    text = re.sub(r'[<>:"/\\|?*]', "_", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len].rstrip(" .")


def get_today_dir() -> Path:
    today = SAVE_DIR / timestamp(False)
    today.mkdir(parents=True, exist_ok=True)
    return today


def image_hash(image: Image.Image) -> str:
    thumb = image.copy()
    thumb.thumbnail((64, 64))
    return hashlib.md5(thumb.tobytes()).hexdigest()


def file_signature(path: Path) -> str:
    try:
        size = path.stat().st_size
        return f"{path.resolve()}::{size}"
    except OSError:
        return str(path.resolve())


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def save_text(text: str) -> None:
    global last_text
    if not text or not text.strip():
        return

    if text == last_text:
        preview = text[:40] + ("..." if len(text) > 40 else "")
        async_beep(880)
        console.print(f"[magenta][^][/magenta] Ignored duplicate text: {preview}")
        return

    last_text = text

    name_part = sanitize_filename(text)
    filename = get_today_dir() / f"{timestamp()}++{name_part}.txt"

    path_str = str(filename)
    if len(path_str) > MAX_PATH_LEN:
        excess = len(path_str) - MAX_PATH_LEN
        name_part = name_part[: max(0, len(name_part) - excess - 4)]
        filename = get_today_dir() / f"{timestamp()}++{name_part}.txt"

    try:
        filename.write_text(text, encoding="utf-8")
        preview = text[:60].replace("\n", " ") + ("..." if len(text) > 60 else "")
        console.print(f"[magenta][✓][/magenta] Saved text → [dim white]{filename.name}[/dim white]")
        append_log("TEXT", f"{filename.name} | {preview}")
        async_beep()
        notify_saved("text", preview or filename.name)
    except OSError as e:
        console.print(f"[magenta][X][/magenta] Failed to save text: {e}", style="red bold")
        async_beep(880)


def save_image(image: Image.Image) -> None:
    global last_image_hash

    if image is None:
        return

    current_hash = image_hash(image)

    if current_hash == last_image_hash:
        console.print("[magenta][^][/magenta] Ignored duplicate image")
        return

    last_image_hash = current_hash

    filename = get_today_dir() / f"{timestamp()}.png"
    try:
        image.save(filename, "PNG")
        console.print(f"[magenta][✓][/magenta] Saved image → [dim white]{filename.name}[/dim white]")
        append_log("IMAGE", f"{filename.name} ({image.width}x{image.height})")
        async_beep()
        notify_saved("image", f"{filename.name} ({image.width}x{image.height})")
    except OSError as e:
        async_beep(880)
        console.print(f"[magenta][X][/magenta] Failed to save image: {e}")


def save_files(paths: list) -> None:
    global last_file_signature

    if not paths:
        return

    for raw in paths:
        try:
            src = Path(raw)
            if not src.is_file():
                continue

            sig = file_signature(src)
            if sig == last_file_signature:
                console.print(f"[magenta][^][/magenta] Ignored duplicate file: {src.name}")
                async_beep(880)
                continue
            last_file_signature = sig

            today = get_today_dir()
            safe_name = sanitize_filename(src.stem) or "file"
            dest_name = f"{timestamp()}++{safe_name}{src.suffix.lower()}"
            dest = today / dest_name

            if len(str(dest)) > MAX_PATH_LEN:
                excess = len(str(dest)) - MAX_PATH_LEN
                safe_name = safe_name[: max(0, len(safe_name) - excess - 4)]
                dest_name = f"{timestamp()}++{safe_name}{src.suffix.lower()}"
                dest = today / dest_name

            shutil.copy2(src, dest)

            kind = "VIDEO" if is_video(src) else "FILE"
            size_mb = src.stat().st_size / (1024 * 1024)
            console.print(
                f"[magenta][✓][/magenta] Saved {kind.lower()} → [dim white]{dest.name}[/dim white]"
            )
            append_log(
                kind,
                f"{dest.name} ← {src} ({size_mb:.2f} MB)",
            )
            async_beep()
            notify_saved(kind.lower(), f"{dest.name} ({size_mb:.2f} MB)")
        except Exception as e:
            console.print(f"[magenta][X][/magenta] Failed to save file {raw}: {e}", style="red")
            async_beep(880)


# ---------------------------------------------------------------------------
# Clipboard monitor
# ---------------------------------------------------------------------------

def monitor_clipboard() -> None:
    global last_sequence

    while running:
        if not paused:
            try:
                sequence = user32.GetClipboardSequenceNumber()
                if sequence != last_sequence:
                    last_sequence = sequence

                    content = ImageGrab.grabclipboard()

                    if isinstance(content, Image.Image):
                        save_image(content)
                    elif isinstance(content, list):
                        save_files(content)
                    else:
                        try:
                            text = pyperclip.paste()
                            if isinstance(text, str) and text.strip():
                                save_text(text)
                        except Exception:
                            pass
            except Exception as error:
                console.print(f"[red][!][/red] Clipboard error: {error}")

        time.sleep(POLL_INTERVAL)


# ==============================================
# Windows startup
# ==============================================

def install_startup() -> None:
    try:
        import win32com.client
    except ImportError:
        console.print("pywin32 is required, run `pip install pywin32`", style="cyan")
        if HAS_TK:
            messagebox.showinfo("Missing dependency", "pywin32 is required.\nRun: pip install pywin32")
        return

    startup = (
        Path(os.environ["APPDATA"])
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )
    shortcut_path = startup / "Clipboard Manager.lnk"

    python_exe = Path(sys.executable)
    pythonw = python_exe.with_name("pythonw.exe")
    if not pythonw.exists():
        pythonw = python_exe

    shell = win32com.client.Dispatch("WScript.Shell")
    shortcut = shell.CreateShortCut(str(shortcut_path))
    shortcut.Targetpath = str(pythonw)
    shortcut.Arguments = f'"{Path(__file__).resolve()}"'
    shortcut.WorkingDirectory = str(Path(__file__).resolve().parent)
    shortcut.Description = "Local Clipboard Manager"
    shortcut.save()
    console.print("[magenta][✓][/magenta] Installed in Windows Startup folder")


# ==============================================
# System tray
# ==============================================

def create_icon(is_paused: bool = False) -> Image.Image:
    bg = (28, 28, 36)
    board = (70, 130, 220) if not is_paused else (90, 95, 110)
    line = (255, 255, 255) if not is_paused else (180, 185, 195)
    status = (80, 220, 120) if not is_paused else (255, 160, 50)

    image = Image.new("RGBA", (64, 64), (*bg, 255))
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle((14, 10, 50, 56), radius=6, fill=board)
    draw.rounded_rectangle((24, 4, 40, 14), radius=3, fill=(200, 200, 210))
    draw.rectangle((28, 7, 36, 11), fill=bg)

    draw.rectangle((22, 22, 42, 26), fill=line)
    draw.rectangle((22, 32, 42, 36), fill=line)
    draw.rectangle((22, 42, 36, 46), fill=line)

    draw.ellipse((46, 46, 58, 58), fill=status)
    draw.ellipse((48, 48, 56, 56), fill=(255, 255, 255) if not is_paused else (40, 40, 45))

    return image


def status_title() -> str:
    if paused:
        return "Clipboard Manager  •  Paused"
    return "Clipboard Manager  •  Running"


def update_tray_appearance() -> None:
    if icon is None:
        return
    try:
        icon.icon = create_icon(is_paused=paused)
        icon.title = status_title()
    except Exception:
        pass


def set_paused(value: bool, notify: bool = True) -> None:
    global paused
    if paused == value:
        return
    paused = value
    update_tray_appearance()
    persist_runtime_settings()
    state = "Paused" if paused else "Resumed"
    console.print(f"[yellow]{'[||]' if paused else '[>]'}[/yellow] {state}")
    if notify and icon is not None:
        try:
            icon.notify(
                f"Monitoring is now {'paused' if paused else 'active'}",
                "Clipboard Manager",
            )
        except Exception:
            pass


def toggle_pause(icon_ref=None, item=None):
    set_paused(not paused)


def open_folder(icon_ref=None, item=None):
    os.startfile(str(SAVE_DIR))


def exit_program(icon_ref=None, item=None):
    global running
    persist_runtime_settings()
    running = False
    if icon_ref is not None:
        icon_ref.stop()
    elif icon is not None:
        icon.stop()


def startup_action(icon_ref=None, item=None):
    try:
        install_startup()
        if icon is not None:
            try:
                icon.notify("Added to Windows Startup", "Clipboard Manager")
            except Exception:
                pass
    except Exception as error:
        console.print(f"[X] Startup installation failed: {error}", style="bold red")


# ==============================================
# UI (tkinter) — opened by left-clicking the tray icon
# ==============================================

def open_ui(icon_ref=None, item=None):
    if not HAS_TK:
        console.print("[red]tkinter not available — cannot open UI[/red]")
        return

    def _run_ui():
        global ui_window

        # If a window is already open, just lift it
        if ui_window is not None:
            try:
                ui_window.lift()
                ui_window.focus_force()
                return
            except tk.TclError:
                ui_window = None

        root = tk.Tk()
        ui_window = root
        root.title("Clipboard Manager")
        root.resizable(False, False)
        root.attributes("-topmost", True)

        # Dark-ish theme colors
        bg = "#1e1e24"
        fg = "#e8e8ec"
        accent = "#4682dc"
        muted = "#8888a0"
        root.configure(bg=bg)

        pad = {"padx": 14, "pady": 6}

        # ---- Header / status ----
        header = tk.Frame(root, bg=bg)
        header.pack(fill="x", **pad)

        status_var = tk.StringVar()
        def refresh_status():
            status_var.set("● Running" if not paused else "● Paused")
            status_lbl.configure(fg="#50dc78" if not paused else "#ffa032")

        status_lbl = tk.Label(
            header, textvariable=status_var, font=("Segoe UI", 14, "bold"),
            bg=bg, fg="#50dc78",
        )
        status_lbl.pack(side="left")
        refresh_status()

        tk.Label(
            header, text="  left-click tray icon to reopen",
            font=("Segoe UI", 8), bg=bg, fg=muted,
        ).pack(side="right")

        # ---- Preferences ----
        prefs = tk.LabelFrame(
            root, text=" Preferences ", font=("Segoe UI", 9),
            bg=bg, fg=fg, bd=1, relief="groove",
        )
        prefs.pack(fill="x", padx=14, pady=8)

        beep_var = tk.BooleanVar(value=beep_enabled)
        notify_var = tk.BooleanVar(value=notify_on_save)

        def on_beep():
            global beep_enabled
            beep_enabled = beep_var.get()
            persist_runtime_settings()

        def on_notify():
            global notify_on_save
            notify_on_save = notify_var.get()
            persist_runtime_settings()

        tk.Checkbutton(
            prefs, text="Beep on save / ignore",
            variable=beep_var, command=on_beep,
            bg=bg, fg=fg, selectcolor="#2a2a34",
            activebackground=bg, activeforeground=fg,
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=10, pady=4)

        tk.Checkbutton(
            prefs, text="Windows notification every time an item is saved",
            variable=notify_var, command=on_notify,
            bg=bg, fg=fg, selectcolor="#2a2a34",
            activebackground=bg, activeforeground=fg,
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=10, pady=4)

        # ---- Actions ----
        actions = tk.Frame(root, bg=bg)
        actions.pack(fill="x", **pad)

        def do_toggle():
            set_paused(not paused)
            refresh_status()
            pause_btn.configure(
                text="Resume monitoring" if paused else "Pause monitoring"
            )

        pause_btn = tk.Button(
            actions,
            text="Resume monitoring" if paused else "Pause monitoring",
            command=do_toggle,
            font=("Segoe UI", 10),
            bg=accent, fg="white", relief="flat", padx=12, pady=6,
            cursor="hand2",
        )
        pause_btn.pack(fill="x", pady=3)

        tk.Button(
            actions, text="Open history folder",
            command=open_folder,
            font=("Segoe UI", 10),
            bg="#2a2a34", fg=fg, relief="flat", padx=12, pady=6,
            cursor="hand2",
        ).pack(fill="x", pady=3)

        tk.Button(
            actions, text="Install on Windows Startup",
            command=startup_action,
            font=("Segoe UI", 10),
            bg="#2a2a34", fg=fg, relief="flat", padx=12, pady=6,
            cursor="hand2",
        ).pack(fill="x", pady=3)

        # ---- Recent log ----
        log_frame = tk.LabelFrame(
            root, text=" Recent activity ", font=("Segoe UI", 9),
            bg=bg, fg=fg, bd=1, relief="groove",
        )
        log_frame.pack(fill="both", expand=True, padx=14, pady=8)

        log_text = tk.Text(
            log_frame, height=8, width=52, font=("Consolas", 8),
            bg="#141418", fg="#c8c8d4", relief="flat", wrap="word",
            state="disabled",
        )
        log_text.pack(fill="both", expand=True, padx=6, pady=6)

        def load_recent_log():
            log_text.configure(state="normal")
            log_text.delete("1.0", "end")
            try:
                if LOG_FILE.exists():
                    lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
                    for line in lines[-40:]:
                        log_text.insert("end", line + "\n")
                    log_text.see("end")
                else:
                    log_text.insert("end", "(no activity yet)\n")
            except OSError:
                log_text.insert("end", "(could not read log)\n")
            log_text.configure(state="disabled")

        load_recent_log()

        tk.Button(
            log_frame, text="Refresh log",
            command=load_recent_log,
            font=("Segoe UI", 8),
            bg="#2a2a34", fg=muted, relief="flat", cursor="hand2",
        ).pack(anchor="e", padx=6, pady=(0, 6))

        # ---- Footer ----
        footer = tk.Frame(root, bg=bg)
        footer.pack(fill="x", padx=14, pady=(0, 12))

        tk.Label(
            footer,
            text=f"Settings: {SETTINGS_FILE.name}",
            font=("Segoe UI", 8), bg=bg, fg=muted,
        ).pack(side="left")

        def do_exit():
            if messagebox.askyesno("Exit", "Stop Clipboard Manager completely?"):
                root.destroy()
                exit_program()

        tk.Button(
            footer, text="Exit app",
            command=do_exit,
            font=("Segoe UI", 9),
            bg="#5a2030", fg="#ffccd5", relief="flat", padx=10, pady=4,
            cursor="hand2",
        ).pack(side="right")

        def on_close():
            global ui_window
            ui_window = None
            root.destroy()

        root.protocol("WM_DELETE_WINDOW", on_close)

        # Center roughly near tray
        root.update_idletasks()
        w, h = root.winfo_width(), root.winfo_height()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"+{sw - w - 40}+{sh - h - 80}")

        root.mainloop()
        ui_window = None

    threading.Thread(target=_run_ui, daemon=True).start()


def signal_handler(signum, frame):
    global running, icon
    console.print("\n[!] Shutting down...", style="bold yellow")
    persist_runtime_settings()
    running = False
    if icon is not None:
        icon.stop()


def main() -> None:
    global icon, running, paused

    signal.signal(signal.SIGINT, signal_handler)

    # Load or create settings.env
    settings = load_settings()
    apply_settings(settings)

    # Startup feedback (respects BEEP preference)
    if beep_enabled:
        winsound.Beep(1760, 120)

    append_log("SESSION", f"Clipboard Manager started (paused={paused})")

    monitor = threading.Thread(target=monitor_clipboard, daemon=True)
    monitor.start()

    # Default item = left-click opens the UI
    menu = pystray.Menu(
        Item("Open Clipboard Manager", open_ui, default=True),
        Item("Open history folder", open_folder),
        Item(
            lambda text: "Resume monitoring" if paused else "Pause monitoring",
            toggle_pause,
        ),
        Item("Install on Windows Startup", startup_action),
        pystray.Menu.SEPARATOR,
        Item("Exit", exit_program),
    )

    icon = pystray.Icon(
        "ClipboardManager",
        create_icon(is_paused=paused),
        status_title(),
        menu,
    )

    def _notify_started():
        time.sleep(0.5)
        try:
            icon.notify(
                "Left-click the icon to open the menu. Right-click for quick actions.",
                "Clipboard Manager",
            )
        except Exception:
            pass

    threading.Thread(target=_notify_started, daemon=True).start()

    try:
        icon.run()
    except KeyboardInterrupt:
        pass
    finally:
        running = False
        persist_runtime_settings()
        append_log("SESSION", "Clipboard Manager stopped")
        console.print("[✓] Clipboard Manager stopped", style="purple")


if __name__ == "__main__":
    main()
