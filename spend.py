"""The money cap. Spend is kept in a small file, so it survives across separate runs.

- CAP ($10.00): no model call is made once total spend reaches this.
- STOP ($9.50): no new interview is started once total spend reaches this.
Cost is counted from the token counts each call returns, at published prices.
"""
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
        self.path = path
        self.spent = 0.0
        if os.path.exists(path):
            with open(path) as f:
                self.spent = float(json.load(f)["spent_usd"])
        self.spent = max(self.spent, floor)

    def add(self, usd):
        """Count a call's cost and save the new total straight away."""
        self.spent += usd
        tmp = str(self.path) + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"spent_usd": round(self.spent, 6)}, f)
        os.replace(tmp, self.path)

    def check_call(self):
        """Raise CapReached if another call would start at or past the hard cap."""
        if self.spent >= CAP:
            raise CapReached("hard cap $%.2f reached (spent $%.4f)" % (CAP, self.spent))

    def may_start(self):
        """True if a new interview may start (spend still under $9.50)."""
        return self.spent < STOP
