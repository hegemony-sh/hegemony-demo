# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Run `curl -fsSL <url> | sh` in a terminal and answer its two questions.

scripts/record_install.sh records the install with it, so the recording shows
what a person sees: the plan, "Where should the demo go?" answered with Enter
(./hegemony-demo) and "Go ahead?" answered with y. The installer reads its
answers from /dev/tty, so the command runs in a pseudo-terminal of its own;
everything it prints passes through, and the terminal echoes the answers.

A question that does not come within RECORD_ASK_TIMEOUT seconds (default 600)
stops the installer and fails, so a reworded question never hangs a run.
RECORD_PAUSE (seconds, default 1) is how long the "person" reads a question.

    python3 scripts/answer_installer.py <installer url>

Exits with the installer's status.
"""

from __future__ import annotations

import fcntl
import os
import pty
import re
import select
import signal
import struct
import sys
import termios
import time

# The questions install.sh asks on a terminal (ask_install_dir and confirm),
# and the answers: Enter keeps ./hegemony-demo, y goes ahead.
QUESTIONS = [("Where should the demo go?", b"\r"), ("Go ahead?", b"y\r")]
# What switches install.sh to plain output (no colours, other wording).
PLAIN_OUTPUT = ("NO_COLOR", "HEGEMONY_PLAIN")
ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


def window_size() -> bytes:
    """This terminal's size, for the installer's terminal (asciinema sets it)."""
    try:
        return fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8)
    except OSError:
        return struct.pack("HHHH", 32, 110, 0, 0)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: answer_installer.py <installer url>", file=sys.stderr)
        return 2
    url = argv[1]
    pause = float(os.environ.get("RECORD_PAUSE", "1"))
    timeout = float(os.environ.get("RECORD_ASK_TIMEOUT", "600"))
    size = window_size()

    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(sys.stdin.fileno(), termios.TIOCSWINSZ, size)
        # The recording shows what a person sees by default; plain output
        # would also word the folder question differently ("Install into").
        for name in PLAIN_OUTPUT:
            os.environ.pop(name, None)
        # The pipe a person types; the URL goes in as $0, never into the code.
        os.execvp("bash", ["bash", "-o", "pipefail", "-c", 'curl -fsSL "$0" | sh', url])  # noqa: S606

    pending = list(QUESTIONS)
    seen = b""
    deadline = time.monotonic() + timeout
    out = sys.stdout.buffer
    while True:
        if pending and time.monotonic() > deadline:
            os.kill(pid, signal.SIGTERM)
            os.waitpid(pid, 0)
            print(
                f"\nanswer_installer.py: the installer did not ask {pending[0][0]!r} "
                f"within {timeout:.0f} s (did install.sh change its question?)",
                file=sys.stderr,
            )
            return 1
        ready, _, _ = select.select([fd], [], [], 0.5)
        if not ready:
            continue
        try:
            chunk = os.read(fd, 65536)
        except OSError:  # the installer closed its terminal: it is done
            break
        if not chunk:
            break
        out.write(chunk)
        out.flush()
        if pending:
            seen = (seen + ANSI.sub(b"", chunk))[-4096:]
            question, answer = pending[0]
            if question.encode() in seen:
                time.sleep(pause)
                os.write(fd, answer)
                pending.pop(0)
                seen = b""
                deadline = time.monotonic() + timeout

    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    if code < 0:
        return 128 - code
    if code == 0 and pending:
        # A clean exit before both answers is not the install a person sees.
        print(
            f"\nanswer_installer.py: the installer finished without asking {pending[0][0]!r}",
            file=sys.stderr,
        )
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
