# clipboard-manager

Lightweight Windows clipboard manager that saves text, images, and videos (files) with timestamps.

## Features

- **Text** – saved as `.txt` with a sanitized preview in the filename
- **Images** – saved as `.png`
- **Videos / files** – when you copy file(s) in Explorer (or apps that put paths on the clipboard), video files (and other files) are copied into the history folder
- **Persistent log** – every copy is recorded with a timestamp in  
  `Documents/ClipboardHistory/clipboard_log.txt`
- System tray icon (pause / resume, open history folder, install to startup)
- Daily subfolders under `Documents/ClipboardHistory`
- Duplicate detection for text, images, and files

## Requirements

```
pip install -r requirements.txt
```

Optional (for "Install on Windows Startup"):

```
pip install pywin32
```

## Usage

```
python console.py
```

History lives in `%USERPROFILE%\Documents\ClipboardHistory`.
The main log file is `clipboard_log.txt` in that folder.
