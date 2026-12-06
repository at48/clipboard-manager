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

# ==============================================
# Configuration
# ==============================================
BEEPS = False  # plays a beep every clipboard usage.
SAVE_DIR = Path.home() / "Documents" / "ClipboardHistory"
SAVE_DIR.mkdir(parents=True, exist_ok=True)

LOG_FILE = SAVE_DIR / "clipboard_log.txt"

POLL_INTERVAL = 0.8
MAX_NAME_CHARS = 40
MAX_PATH_LEN = 259

# Common video extensions (case-insensitive)
VIDEO_EXTENSIONS = {
    ".mp4", ".avi", ".mov", ".mkv", ".webm", ".wmv", ".flv",
    ".m4v", ".mpeg", ".mpg", ".3gp", ".ts", ".m2ts", ".vob",
}

user32 = ctypes.windll.user32

running = True
paused = False
last_sequence = user32.GetClipboardSequenceNumber()
icon = None

# Deduplication state
last_text: str | None = None
last_image_hash: str | None = None
last_file_signature: str | None = None  # path + size for files/videos

# ==============================================
# Helpers
# ==============================================
console = Console()
# Short startup beep so you know it launched even under pythonw
winsound.Beep(1760, 120)


def async_beep(freq=1760, duration=150):
    if not BEEPS:
        return
    threading.Thread(
        target=winsound.Beep,
        args=(freq, duration),
        daemon=True,
    ).start()


def timestamp(precise: bool = True) -> str:
    if precise:
        return datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    return datetime.now().strftime("%Y-%m-%d")


def log_timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def append_log(entry_type: str, details: str) -> None:
    """Append a line to the main-folder log of copies + timestamps."""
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
    # Detect dupes.
    # Resize to a small thumbnail so hashing is less computationally intensive.
    thumb = image.copy()
    thumb.thumbnail((64, 64))
    return hashlib.md5(thumb.tobytes()).hexdigest()


def file_signature(path: Path) -> str:
    """Simple signature for file deduplication (path + size)."""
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
    except OSError as e:
        async_beep(880)
        console.print(f"[magenta][X][/magenta] Failed to save image: {e}")


def save_files(paths: list) -> None:
    """Handle file paths from clipboard (videos and other files)."""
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
            # Preserve original extension and a readable name
            safe_name = sanitize_filename(src.stem) or "file"
            dest_name = f"{timestamp()}++{safe_name}{src.suffix.lower()}"
            dest = today / dest_name

            # Avoid extremely long paths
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
                        # List of file paths (common when copying files/videos in Explorer)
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
    """
    Distinct clipboard-style icon.
    Running  = bright blue board + white lines + green status dot
    Paused   = muted board + orange status dot
    """
    bg = (28, 28, 36)
    board = (70, 130, 220) if not is_paused else (90, 95, 110)
    line = (255, 255, 255) if not is_paused else (180, 185, 195)
    status = (80, 220, 120) if not is_paused else (255, 160, 50)  # green / orange

    image = Image.new("RGBA", (64, 64), (*bg, 255))
    draw = ImageDraw.Draw(image)

    # Clipboard body
    draw.rounded_rectangle((14, 10, 50, 56), radius=6, fill=board)
    # Clip at top
    draw.rounded_rectangle((24, 4, 40, 14), radius=3, fill=(200, 200, 210))
    draw.rectangle((28, 7, 36, 11), fill=bg)

    # Content lines
    draw.rectangle((22, 22, 42, 26), fill=line)
    draw.rectangle((22, 32, 42, 36), fill=line)
    draw.rectangle((22, 42, 36, 46), fill=line)

    # Status dot (bottom-right) so you can see running vs paused at a glance
    draw.ellipse((46, 46, 58, 58), fill=status)
    draw.ellipse((48, 48, 56, 56), fill=(255, 255, 255) if not is_paused else (40, 40, 45))

    return image


def status_title() -> str:
    if paused:
        return "Clipboard Manager  •  Paused"
    return "Clipboard Manager  •  Running"


def update_tray_appearance() -> None:
    """Refresh icon image + tooltip so status is obvious under pythonw."""
    if icon is None:
        return
    try:
        icon.icon = create_icon(is_paused=paused)
        icon.title = status_title()
    except Exception:
        pass


def toggle_pause(icon_ref, item):
    global paused
    paused = not paused
    update_tray_appearance()
    state = "Paused" if paused else "Resumed"
    console.print(f"[yellow]{'[||]' if paused else '[>]'}[/yellow] {state}")
    try:
        icon_ref.notify(
            f"Monitoring is now {'paused' if paused else 'active'}",
            "Clipboard Manager",
        )
    except Exception:
        pass


def open_folder(icon_ref, item):
    os.startfile(str(SAVE_DIR))


def exit_program(icon_ref, item):
    global running
    running = False
    icon_ref.stop()


def startup_action(icon_ref, item):
    try:
        install_startup()
        try:
            icon_ref.notify("Added to Windows Startup", "Clipboard Manager")
        except Exception:
            pass
    except Exception as error:
        console.print(f"[X] Startup installation failed: {error}", style="bold red")


def signal_handler(signum, frame):
    global running, icon
    console.print("\n[!] Shutting down...", style="bold yellow")
    running = False
    if icon is not None:
        icon.stop()


def main() -> None:
    global icon, running
    signal.signal(signal.SIGINT, signal_handler)

    # Ensure log file exists and note session start
    append_log("SESSION", "Clipboard Manager started")

    monitor = threading.Thread(target=monitor_clipboard, daemon=True)
    monitor.start()

    menu = pystray.Menu(
        Item("Open Clipboard History", open_folder),
        Item(
            lambda text: "Resume monitoring" if paused else "Pause monitoring",
            toggle_pause,
        ),
        Item("Install on Windows Startup", startup_action),
        Item("Exit", exit_program),
    )

    icon = pystray.Icon(
        "ClipboardManager",
        create_icon(is_paused=False),
        status_title(),
        menu,
    )

    # Show a Windows notification so it's obvious the app launched under pythonw
    def _notify_started():
        time.sleep(0.4)  # let the tray icon appear first
        try:
            icon.notify(
                "Running in the system tray. Right-click the icon for options.",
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
        append_log("SESSION", "Clipboard Manager stopped")
        console.print("[✓] Clipboard Manager stopped", style="purple")


if __name__ == "__main__":
    main()
