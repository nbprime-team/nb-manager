# -*- coding: utf-8 -*-
"""Tiny crash log for the calculator.

Every line is written to two files.  If the device resets while one file is
being truncated/written, the other still holds the previous complete log.
MicroPython's append mode is unreliable, so the whole (small) log is rewritten
each time.
"""

try:
    import uio
except ImportError:
    import io as uio

LOG = "nbmanager.log"
BAK = "nbmanager.log.bak"

# A dozen bytes rewritten before every risky step: when the big log stops
# updating (write failed, or the device died mid-rewrite) this still names the
# stage that was about to run.
STAGE = "nbmanager-stage.txt"


class BootLog:
    def __init__(self, tag="boot"):
        self.lines = b""
        # Keep the previous boot's log: a reset/auto-restart can otherwise
        # overwrite exactly the log we need.
        old = self._read(LOG)
        if not old or not old.endswith(b"\n"):
            alt = self._read(BAK)
            if len(alt) > len(old):
                old = alt
        if old:
            self._write_file(LOG + ".prev", old)
        self.write("=== %s ===" % tag)

    @staticmethod
    def _read(path):
        try:
            f = uio.FileIO(path, "r")
            data = f.read()
            f.close()
            return data
        except Exception:
            return b""

    @staticmethod
    def _write_file(path, data):
        try:
            f = uio.FileIO(path, "w")
            f.write(data)
            f.close()
            return True
        except Exception:
            return False

    def write(self, msg):
        try:
            line = (str(msg) + "\n").encode("utf-8")
        except Exception:
            line = b"?\n"
        self.lines += line
        if len(self.lines) > 32768:
            self.lines = self.lines[-32768:]
        self._write_file(LOG, self.lines)
        self._write_file(BAK, self.lines)

    def flush(self):
        self._write_file(LOG, self.lines)
        self._write_file(BAK, self.lines)

    def stage(self, name):
        """Mark the step about to run.  Deliberately tiny and separate from
        the byte log so one failing write cannot hide the other."""
        self._write_file(STAGE, (str(name) + "\n").encode("utf-8"))

    __call__ = write
