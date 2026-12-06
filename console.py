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
import threading

import rich
from rich.console import Console

from datetime import datetime
from pathlib import Path

import pyperclip
import pystray
from PIL import Image, ImageDraw, ImageGrab
from pystray import MenuItem as Item

# ==============================================
# Configuration
# ==============================================
BEEPS = False # plays a beep every clipboard usage.
SAVE_DIR = Path.home() / "Documents" / "ClipboardHistory"
SAVE_DIR.mkdir(parents=True, exist_ok=True)


POLL_INTERVAL = .8
MAX_NAME_CHARS = 40
MAX_PATH_LEN = 259

user32 = ctypes.windll.user32

running = True
paused = False
last_sequence = user32.GetClipboardSequenceNumber()
icon = None

# Deduplication state
last_text: str | None = None
last_image_hash: str | None = None


# ==============================================
# Helpers
# ==============================================
console = Console()
winsound.Beep(1760, 150) # mandatory beep

def async_beep(freq=1760, duration=150):
    if not BEEPS:
        return
    threading.Thread(
        target=winsound.Beep, 
        args=(freq, duration), 
        daemon=True
    ).start()

def timestamp(precise: bool = True) -> str:
    if precise:
        return datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    return datetime.now().strftime("%Y-%m-%d")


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
        console.print(f"[magenta][✓][/magenta] Saved text → [dim white]{filename.name}[/dim white]")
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
        async_beep()
    except OSError as e:
        async_beep(880)
        console.print(f"[magenta][X][/magenta] Failed to save image: {e}")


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

def create_icon() -> Image.Image:
    image = Image.new("RGB", (64, 64), (35, 35, 45))
    draw = ImageDraw.Draw(image)
    draw.rectangle((15, 10, 49, 54), fill=(100, 160, 255))
    draw.rectangle((23, 20, 41, 24), fill="white")
    draw.rectangle((23, 30, 41, 34), fill="white")
    draw.rectangle((23, 40, 37, 44), fill="white")
    return image


def toggle_pause(icon, item):
    global paused
    paused = not paused
    console.print("[yellow][||][/yellow] Paused" if paused else "[yellow][>][/yellow] Resumed")

def open_folder(icon, item):
    os.startfile(str(SAVE_DIR))

def exit_program(icon, item):
    global running
    running = False
    icon.stop()

def startup_action(icon, item):
    try:
        install_startup()
    except Exception as error:
        console.print(f"[X] Startup installation failed: {error}", style="bold red")

def signal_handler(signum, frame):
    global running, icon
    console.print("\n[!] Shutting down...", style="bold yellow")
    running = False
    if icon is not None:
        icon.stop()

def main() -> None:
    global icon
    signal.signal(signal.SIGINT, signal_handler)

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
        create_icon(),
        "Clipboard Manager",
        menu,
    )
    try:
        icon.run()
    except KeyboardInterrupt:
        pass
    finally:
        running = False
        console.print("[✓] Clipboard Manager stopped", style="purple")

if __name__ == "__main__":
    main()
