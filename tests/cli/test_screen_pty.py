"""A real terminal: no startup key, no scrolling transcript, and clean restoration."""

import os
import shutil
import signal
import subprocess
import sysconfig
import time
from pathlib import Path

import pytest


@pytest.mark.skipif(os.name != "posix", reason="uses a POSIX pseudo-terminal")
@pytest.mark.parametrize("ending", ["quit", "interrupt", "terminate", "hangup", "typed_ahead"])
def test_fullscreen_lifecycle(tmp_path, ending):
    import fcntl
    import pty
    import select
    import struct
    import termios

    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "mock_report.json"
    (tmp_path / "report.json").write_bytes(fixture.read_bytes())
    master, slave = pty.openpty()
    saved = termios.tcgetattr(slave)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
    env = dict(os.environ, TERM="xterm-256color", NO_COLOR="1")
    for name in ("PYTHONPATH", "COLUMNS", "LINES"):
        env.pop(name, None)
    executable = shutil.which("greenline", path=sysconfig.get_path("scripts"))
    assert executable
    proc = subprocess.Popen([executable], cwd=tmp_path, env=env, stdin=slave, stdout=slave, stderr=slave)
    output = bytearray()
    pos = 0

    def until(marker, timeout=10):
        nonlocal pos
        deadline = time.monotonic() + timeout
        while marker not in output[pos:]:
            assert time.monotonic() < deadline, bytes(output[-1000:])
            if select.select([master], [], [], 0.2)[0]:
                output.extend(os.read(master, 65536))
        pos = output.index(marker, pos) + len(marker)

    try:
        # Interpreter/package startup on a mounted filesystem can be much slower than a redraw.
        until(b"\x1b[?1049h", timeout=45)
        until(b"working tree")
        until(b"R Run")  # no input sent yet
        assert not termios.tcgetattr(slave)[3] & (termios.ECHO | termios.ICANON)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 12, 80, 0, 0))
        until(b"\x1b[12;1H")  # resize redraws the footer without another key
        until(b"R Run")
        os.write(master, b"\x1b[B\x1b[B\x1b[C")  # skip "Project folder", then next action
        until(b"Second ref (B)")
        os.write(master, b"\x1b[C")  # show the saved fixture without calling the real analyzer
        until(b"Saved report")
        os.write(master, b"r")
        until(b"Fixture preview")
        until(b"F Severity")
        os.write(master, b"\x1b[C")
        until(b"PgUp/PgDn")
        os.write(master, b"\x1b[D\x1b[D")
        until(b"Workspace")
        if ending == "interrupt":
            proc.send_signal(signal.SIGINT)
        elif ending in ("terminate", "hangup"):  # killed, or the terminal tab was closed
            proc.send_signal(signal.SIGTERM if ending == "terminate" else signal.SIGHUP)
        elif ending == "typed_ahead":  # a pasted command after the quit key must not reach the shell
            os.write(master, b"qecho leaked\r")
        else:
            os.write(master, b"q")
        until(b"\x1b[?1049l")
        until(b"\x1b[?25h")
        expected = {"terminate": 128 + signal.SIGTERM, "hangup": 128 + signal.SIGHUP}.get(ending, 0)
        assert proc.wait(timeout=5) == expected
        assert termios.tcgetattr(slave) == saved
        assert not select.select([slave], [], [], 0.2)[0]  # no leftover input waiting for the shell
        assert output.count(b"\x1b[?1049h") == 1
        assert b"\n" not in output  # only cursor-addressed writes, never advancing shell history
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(slave)
        os.close(master)
