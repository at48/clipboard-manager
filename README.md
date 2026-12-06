# clipboard-manager

Lightweight Windows clipboard manager that saves text, images, and videos (files) with timestamps.

## Features

- **Text** – saved as `.txt` with a sanitized preview in the filename
- **Images** – saved as `.png`
- **Videos / files** – when you copy file(s) in Explorer, they are copied into the history folder
- **Persistent log** – every copy is recorded in `Documents/ClipboardHistory/clipboard_log.txt`
- **Settings file** – preferences live in `Documents/ClipboardHistory/settings.env` (created automatically)
- **UI** – left-click the tray icon to open a control panel (pause, prefs, recent log)
- System tray icon with live status (green = running, orange = paused)
- Optional beep and Windows notification on every save
- Remembers paused state across restarts

## Settings (`settings.env`)

Created on first run. Example:

```
BEEP=true
PAUSED=false
NOTIFY_ON_SAVE=false
```

| Key | Default | Meaning |
|-----|---------|---------|
| `BEEP` | `true` | Play a short beep when something is saved (or ignored as duplicate) |
| `PAUSED` | `false` | Start paused / remember last pause state |
| `NOTIFY_ON_SAVE` | `false` | Show a Windows toast every time an item is saved |

You can edit the file by hand or toggle options in the UI.

## Requirements

```
pip install -r requirements.txt
```

Optional (for "Install on Windows Startup"):

```
pip install pywin32
```

tkinter is used for the UI (usually included with Python on Windows).

## Usage

```
python console.py
# or, no console window:
pythonw console.py
```

- **Left-click** tray icon → open the control panel
- **Right-click** → quick menu (pause, open folder, exit)

History and settings live in `%USERPROFILE%\Documents\ClipboardHistory`.
