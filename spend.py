"""The money cap. Spend is kept in a small file, so it survives across separate runs.

- CAP ($10.00): no model call is made once total spend reaches this.
- STOP ($9.50): no new interview is started once total spend reaches this.
Cost is counted from the token counts each call returns, at published prices, plus a
pessimistic charge for calls that failed after they may have been billed.

Every read and write takes a lock on the file and re-reads it, so two runs on the same
file add up together instead of each spending the full cap.
"""
import fcntl
import json
import os

CAP = 10.00
STOP = 9.50


class CapReached(Exception):
    """Total spend has reached the hard cap; no more calls."""


class Spend:
    def __init__(self, path, floor=0.0):
        """`floor` is the cost already written in the interview records. If the spend file
        is lost or behind, spend never counts as less than that."""
        self.path = str(path)
        self.floor = floor
        self._locked(lambda total: total)  # create the file if it is missing

    def _locked(self, change):
        """Lock the file, read the total, apply `change(total) -> new total`, write it back."""
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        with os.fdopen(fd, "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                text = f.read().strip()
                total = max(float(json.loads(text)["spent_usd"]) if text else 0.0, self.floor)
                new = change(total)
                if new != total or not text:
                    f.seek(0)
                    f.truncate()
                    f.write(json.dumps({"spent_usd": round(new, 6)}))
                    f.flush()
                    os.fsync(f.fileno())
                return new
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    @property
    def spent(self):
        """Total spend, re-read from the file."""
        return self._locked(lambda total: total)

    def add(self, usd):
        """Count a call's cost on top of whatever the file says now."""
        return self._locked(lambda total: total + usd)

    def check_call(self):
        """Raise CapReached if another call would start at or past the hard cap."""
        total = self.spent
        if total >= CAP:
            raise CapReached("hard cap $%.2f reached (spent $%.4f)" % (CAP, total))

    def may_start(self):
        """True if a new interview may start (spend still under $9.50)."""
        return self.spent < STOP
