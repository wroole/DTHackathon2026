"""Keyboard directory/file picker. Browsing never changes the process cwd."""

from __future__ import annotations

import os
from pathlib import Path

from greenline import messages
from greenline.render.screen import Screen, move


def pick_path(screen: Screen, title: str, start: Path, *, suffixes: tuple[str, ...] = ()) -> Path | None:
    directory = not suffixes
    current = start.absolute() if start.is_dir() else start.absolute().parent
    highlight = start.absolute()
    notice = ""
    while True:
        entries: list[tuple[str, Path, bool]] = []
        if directory:
            entries.append((messages.LAUNCH_CURRENT, current, True))
        if current != current.parent:
            entries.append((messages.LAUNCH_PARENT, current.parent, True))
        elif os.name == "nt":
            entries.extend((drive, Path(drive), True) for drive in os.listdrives() if Path(drive) != current)
        try:
            children = []
            for child in current.iterdir():
                is_dir = child.is_dir()
                if is_dir or (child.suffix.lower() in suffixes and child.is_file()):
                    children.append((child.name + ("/" if is_dir else ""), child, is_dir))
            entries.extend(sorted(children, key=lambda item: (not item[2], item[0].casefold(), item[0])))
        except OSError:
            notice = messages.LAUNCH_PICK_ERROR

        rows = [name for name, _, _ in entries]
        index = next((i for i, (_, path, _) in enumerate(entries) if path == highlight), 0)
        while True:
            screen.draw(title, notice or str(current), rows, messages.LAUNCH_PICK_HINT, focus=index)
            key = screen.key()
            if key in ("esc", "q"):
                return None
            if key == "/":
                value = screen.edit(title, str(current))
                if value:
                    try:
                        path = (current / Path(value).expanduser()).absolute()
                        if (directory and path.is_dir()) or (path.is_file() and path.suffix.lower() in suffixes):
                            return path
                        if path.is_dir():
                            current, highlight, notice = path, path, ""
                            break
                    except (OSError, RuntimeError, ValueError):
                        pass
                    notice = messages.LAUNCH_BAD_PATH
            elif key == "left" and current != current.parent:
                highlight, current, notice = current, current.parent, ""
                break
            elif key in ("enter", "right", " ") and entries:
                _, path, is_dir = entries[index]
                if not is_dir or (directory and (path == current or (key == " " and path != current.parent))):
                    return path
                highlight, current, notice = current, path, ""
                break
            else:
                index = move(key, index, len(rows), screen.capacity)
