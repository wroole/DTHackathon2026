"""Alternate-screen viewport and single-key input shared by setup and reports."""

from __future__ import annotations

import codecs
import os
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from greenline import messages
from greenline.render.style import TUI_BORDER, TUI_BRAND, TUI_FOCUS, TUI_HINT


class ScreenUnavailable(Exception):
    pass


_ANSI = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
         "1~": "home", "7~": "home", "4~": "end", "8~": "end", "3~": "delete",
         "5~": "pageup", "6~": "pagedown", "Z": "backtab"}
_WINDOWS = {"H": "up", "P": "down", "M": "right", "K": "left", "G": "home", "O": "end",
            "I": "pageup", "Q": "pagedown", "S": "delete", "\x0f": "backtab"}
_SINGLE = {"\r": "enter", "\n": "enter", "\t": "tab", "\x08": "backspace", "\x7f": "backspace",
           "\x15": "clear"}


@contextmanager
def _input_mode(console: Console) -> Iterator[Callable[[float], str | None]]:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.windll.kernel32
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(console.file.fileno()))
        mode = wintypes.DWORD()
        vt_output = 0x0001 | 0x0004  # ENABLE_PROCESSED_OUTPUT | ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or not kernel.SetConsoleMode(handle, mode.value | vt_output):
            raise ScreenUnavailable
        legacy = console.legacy_windows
        try:
            console.legacy_windows = False  # VT processing is now enabled on this handle

            def read_win(timeout: float) -> str | None:
                deadline = time.monotonic() + timeout
                while not msvcrt.kbhit():
                    if time.monotonic() >= deadline:
                        return None
                    time.sleep(0.015)
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    return _WINDOWS.get(msvcrt.getwch(), "unknown")
                return ch

            yield read_win
        finally:
            console.legacy_windows = legacy
            kernel.SetConsoleMode(handle, mode.value)
    else:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        original = termios.tcgetattr(fd)
        decoder = codecs.getincrementaldecoder(sys.stdin.encoding or "utf-8")(errors="replace")

        def read_posix(timeout: float) -> str | None:
            while select.select([fd], [], [], timeout)[0]:
                data = os.read(fd, 1)
                if not data:
                    raise EOFError
                char = decoder.decode(data)
                if char:
                    return char
            return None

        try:
            tty.setcbreak(fd, termios.TCSANOW)
            yield read_posix
        finally:
            # Drop keys typed or pasted ahead that the screen never read; otherwise the shell would
            # run them as commands right after greenline exits.
            termios.tcflush(fd, termios.TCIFLUSH)
            termios.tcsetattr(fd, termios.TCSADRAIN, original)


def single_line(value: str) -> str:
    # Filenames and evidence must not introduce terminal controls or extra rows.
    return "".join(ch if ch.isprintable() else " " for ch in value)


def tail(value: str, width: int) -> str:
    """Keep the filename / insertion point visible at the end of a long path."""
    value = single_line(value)
    reverse = Text(value[::-1])
    if reverse.cell_len <= width:
        return value
    reverse.truncate(max(0, width - 1))
    return "…" + reverse.plain[::-1]


def move(key: str, index: int, count: int, page: int = 1) -> int:
    delta = {"up": -1, "down": 1, "tab": 1, "backtab": -1, "pageup": -page, "pagedown": page,
             "home": -count, "end": count}.get(key, 0)
    return max(0, min(index + delta, count - 1))


class Screen:
    def __init__(self, console: Console, read: Callable[[float], str | None]):
        self.console = console
        self._read = read
        self._size = console.size
        self._pending: str | None = None
        self._original_no_color = console.no_color

    def set_no_color(self, enabled: bool) -> None:
        self.console.no_color = self._original_no_color or enabled

    @property
    def inner_width(self) -> int:
        """Columns available for text inside the frame (last cell, borders and padding removed)."""
        return max(1, self.console.width - 5)

    @property
    def capacity(self) -> int:
        height = self.console.height
        return max(1, height - (5 if height >= 6 else 2))

    def list_capacity(self, pinned: int = 0) -> int:
        """Rows left for the scrolling list when `pinned` fixed lines sit above it."""
        return max(1, self.capacity - pinned) if self.console.height >= 6 else self.capacity

    def draw(self, title: str, subtitle: str, rows: Sequence[str | Text], hint: str, *,
             focus: int | None = None, offset: int = 0, header: Text | None = None,
             border_style: str = TUI_BORDER, pinned: Sequence[Text] = (), indent: bool = False) -> None:
        """One full-screen page: a rounded frame with the title in its top border, a subtitle line,
        `pinned` lines that never scroll (e.g. a search bar), an optional column header (for tables),
        the rows, and the key hints in its bottom border. `indent` keeps the room of the › focus
        marker while no row has the focus, so a table stays aligned with its header."""
        self._size = self.console.size
        width, height = self._size
        width = max(1, width - 1)  # leave the last cell alone, including on auto-wrapping Windows consoles
        capacity = self.list_capacity(len(pinned))
        if focus is not None:
            offset = min(focus // capacity * capacity, max(0, len(rows) - capacity))
        if height < 6:  # too small for a frame: rows and hint only
            lines = [self._row(rows, n, focus) for n in range(offset, offset + capacity)]
            if height >= 3:
                lines.append(Text(" " + hint, style=TUI_HINT))
            for line in lines:
                line.truncate(width, overflow="ellipsis")
            self.console.update_screen(Group(*lines), region=(0, 0, width, height))
            return
        inner = self.inner_width
        top = Text(" greenline ", style=TUI_BRAND)
        top.append(f"· {single_line(title)} ", style="bold")
        if len(rows) > capacity:
            top.append(f"· {offset + 1}–{min(len(rows), offset + capacity)} of {len(rows)} ", style=TUI_HINT)
        lines = [Text(single_line(subtitle)), Text("─" * inner, style=TUI_HINT), *pinned]
        if header is not None:
            lines.append(Text("  ") + header)
        lines.extend(self._row(rows, n, focus, indent) for n in range(offset, offset + capacity))
        for line in lines:
            line.truncate(inner, overflow="ellipsis")
        top.truncate(max(1, width - 4), overflow="ellipsis")
        frame = Panel(Group(*lines), title=top, title_align="left", border_style=border_style,
                      subtitle=Text(f" {hint} ", style=TUI_HINT) if hint else None,
                      subtitle_align="left", padding=(0, 1), width=width, height=height)
        self.console.update_screen(frame, region=(0, 0, width, height))

    @staticmethod
    def _row(rows: Sequence[str | Text], n: int, focus: int | None, indent: bool = False) -> Text:
        """Row n, marked with › and a soft highlight when it has the keyboard focus."""
        focused = n == focus
        row = Text(style=TUI_FOCUS if focused else "")
        if n < len(rows):
            if focus is not None or indent:
                row.append("› " if focused else "  ", style="bold cyan" if focused else "")
            cell = rows[n]
            row.append(cell if isinstance(cell, Text) else single_line(cell))
        return row

    def key(self) -> str:
        while (key := self.poll_key(0.15)) is None:
            pass
        return key

    def poll_key(self, timeout: float = 0) -> str | None:
        if self.console.size != self._size:
            return "resize"
        ch, self._pending = self._pending, None
        ch = ch or self._read(timeout)
        if ch is None:
            return None
        if ch in ("\x03", "\x04", "\x1a"):
            raise EOFError
        if ch != "\x1b":
            return _SINGLE.get(ch, ch)
        prefix = self._read(0.06)
        if prefix not in ("[", "O"):
            self._pending = prefix
            return "esc"
        seq = ""
        while len(seq) < 16:
            c = self._read(0.06)
            if not c:
                break
            seq += c
            if "@" <= c <= "~":
                break
        return _ANSI.get(seq, "unknown")

    def select(self, title: str, subtitle: str, rows: Sequence[str], index: int = 0) -> int | None:
        while True:
            self.draw(title, subtitle, rows, messages.INTERACTIVE_SELECT_HINT, focus=index)
            key = self.key()
            if key in ("esc", "left", "q"):
                return None
            if key in ("enter", "right", " ") and rows:
                return index
            index = move(key, index, len(rows), self.capacity)

    def edit(self, title: str, value: str, subtitle: str = "") -> str | None:
        cursor = len(value)
        while True:
            # Keep the insertion point visible for long paths / refs.
            width = max(1, self.console.width - 6)
            prefix = tail(value[:cursor], width)
            self.draw(title, subtitle, [prefix + "▏" + value[cursor:]], messages.LAUNCH_EDIT_HINT)
            key = self.key()
            if key == "esc":
                return None
            if key in ("tab", "enter"):
                return value
            if key == "clear":
                value, cursor = "", 0
            elif key in ("left", "right", "home", "end"):
                cursor = {"left": max(0, cursor - 1), "right": min(len(value), cursor + 1),
                          "home": 0, "end": len(value)}[key]
            elif key == "backspace" and cursor:
                value, cursor = value[:cursor - 1] + value[cursor:], cursor - 1
            elif key == "delete":
                value = value[:cursor] + value[cursor + 1:]
            elif len(key) == 1 and key.isprintable():
                value, cursor = value[:cursor] + key + value[cursor:], cursor + 1


@contextmanager
def _exit_on_signal() -> Iterator[None]:
    """Being killed (SIGTERM) or losing the terminal (SIGHUP, e.g. a closed tab) normally skips all
    clean-up and leaves the terminal unusable. Turn those signals into a normal exit instead."""
    import signal

    def stop(signum: int, frame: object) -> None:
        raise SystemExit(128 + signum)

    wanted = [s for s in ("SIGTERM", "SIGHUP") if hasattr(signal, s)]
    previous = {name: signal.signal(getattr(signal, name), stop) for name in wanted}
    try:
        yield
    finally:
        for name, handler in previous.items():
            signal.signal(getattr(signal, name), handler)


@contextmanager
def open_screen(console: Console) -> Iterator[Screen]:
    if not console.is_terminal or console.is_dumb_terminal:
        raise ScreenUnavailable
    with _exit_on_signal(), _input_mode(console) as read, console.screen(hide_cursor=True):
        if not console.is_alt_screen:
            raise ScreenUnavailable
        yield Screen(console, read)
