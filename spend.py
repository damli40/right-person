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
    def __init__(self, path, floor=0.0, cap=CAP, stop=STOP, margin=0.0):
        """`floor` is the cost already written in the interview records. If the spend file
        is missing, spend never counts as less than that. `cap` and `stop` default to
        test 1's $10.00 and $9.50; test 2 passes $40.00 and $38.00 (PLAN-2.md rule 6).
        `margin`: no call starts once spend reaches cap - margin, so several processes that
        each start one last call still cannot pass the cap. Test 1 uses 0."""
        self.path = str(path)
        self.floor = floor
        self.cap = cap
        self.stop = stop
        self.margin = margin
        folder, name = os.path.split(os.path.abspath(self.path))
        self.lock_path = os.path.join(folder, ".lock-" + name)
        self._locked(lambda total: total)  # create the file if it is missing

    def _locked(self, change):
        """Take the lock, read the total, apply `change(total) -> new total`, write it back.
        The lock is a separate file, and the total is written to a temp file and renamed over
        the old one, so the spend file is never empty or half written, even if a process dies
        in the middle. A spend file that exists but cannot be read is an error, never a zero."""
        with open(self.lock_path, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                try:
                    with open(self.path) as f:
                        text = f.read().strip()
                except FileNotFoundError:
                    text = None
                if text is None:
                    total = self.floor
                else:
                    total = max(float(json.loads(text)["spent_usd"]), self.floor)
                new = change(total)
                if new != total or text is None:
                    tmp = self.path + ".tmp"
                    with open(tmp, "w") as f:
                        f.write(json.dumps({"spent_usd": round(new, 6)}))
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, self.path)
                return new
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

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
        if total >= self.cap - self.margin:
            raise CapReached("hard cap $%.2f reached (spent $%.4f)" % (self.cap, total))

    def may_start(self):
        """True if a new interview may start (spend still under the stop line, $9.50 in test 1)."""
        return self.spent < self.stop
