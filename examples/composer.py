# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Optional Skydive backend for bounded simulation programs."""

import json
from dataclasses import replace
from threading import Lock

from rua import Control, Profile, Skydive, VisionCallback
from rua.providers import Command

from .primitives import parse

HELP = """run requires {"action":"run","ops":[["left"],["open"]]}. Choose 1-16 arrays per batch. Integers only. Errors stop the batch. World mm: x right, y away, z above table. Arms start horizontal.
["left"] or ["right"] selects the arm. ["down"] rotates it downward in place. ["open"], ["close"], ["cw"], ["ccw"] (twist 15 degrees), ["home"] returns the selected open arm if z>=90. ["xy",x,y] moves horizontally up to 320 mm. ["pixel",u,v] uses the HEAD image 640x480. ["z",height] absolute 3..240. ["wait",ticks] 1..100.
["remember",id] stores a visible appearance. ["match"] waits for a later similar moving track and selects it. ["lead",x] moves at current z to x at predicted crossing y. ["cross"] waits for current tip X crossing then latches velocity for 60 ticks. ["follow",z,ticks,gap] moves XY with track while reaching height and opening over 4..40 ticks at 25 Hz, max combined 9mm/tick. Gap 1=open 0=closed -1=unchanged. No automatic lift, release or return."""


def profile(extra=""):
    return Profile(
        ("head", "left", "right"),
        (Control("run", "Execute ops array"),),
        HELP + extra,
        direct=True,
        idle_seconds=3,
        max_age=3.8,
        action_timeout=35,
        inference_timeout=7,
        max_actions=160,
        max_reconnects=3,
    )


class _Programs:
    segment_size = 16

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.programs = {}
        self.program_lock = Lock()

    def connect(self, task, epoch, log):
        with self.program_lock:
            self.programs.clear()
        super().connect(task, epoch, log)

    def post(self, ev):
        if not isinstance(ev, Command):
            return super().post(ev)
        try:
            ops = parse(ev.payload)
        except (ValueError, TypeError, RecursionError):
            # Only the two no-argument commands can bypass the program parser.
            # Preserve the original payload for strict duplicate-key validation.
            try:
                obj = json.loads(ev.payload) if isinstance(ev.payload, str) else None
            except (ValueError, RecursionError):
                obj = None
            if obj not in ({"action": "cancel"}, {"action": "done"}):
                ev = replace(ev, payload={})
        else:
            if len(ops) > self.segment_size:
                self.log("oversized_segment", ticket=ev.ticket, count=len(ops))
                return super().post(replace(ev, payload={}))
            with self.program_lock:
                key = (ev.epoch, ev.ticket)
                if ev.epoch != self.epoch or ev.ticket is None or key in self.programs:
                    return
                self.programs[key] = ops
                # Bound orphaned entries from discarded predictions.
                while len(self.programs) > 32:
                    self.programs.pop(next(iter(self.programs)))
            self.log("program_received", epoch=ev.epoch, ticket=ev.ticket, ops=ops)
            ev = replace(ev, payload={"action": "run"})
        super().post(ev)

    def claim(self, action):
        if action.name != "run" or action.epoch != self.epoch:
            raise ValueError("not a current program")
        ticket = int(action.id.rsplit("-", 1)[1])
        with self.program_lock:
            ops = self.programs.pop((action.epoch, ticket), None)
        if not ops:
            raise ValueError("missing or already claimed program")
        return ops


class Composer(_Programs, Skydive):
    """Original whole-program interface."""


SEGMENT_SIZE = 4


def segment_profile(base):
    """Ask the model to generate a short prefix and replan on the next frame."""
    if not base.direct or not any(c.name == "run" for c in base.controls):
        raise ValueError("a direct run profile is required")
    help_text = base.help.replace("1-16", f"1-{SEGMENT_SIZE}").replace(
        "Batch to save time.", ""
    )
    return replace(
        base,
        help=help_text
        + """
Stream only the next 1-4 ops per READY. End transit at safe height for overlap.
Predict from that endpoint without repeating it. Recheck contact and failures on fresh images.
""",
    )


class SegmentComposer(Composer):
    """Generate each segment independently. No slicing of a completed program."""

    segment_size = SEGMENT_SIZE

    def ask(self, ticket, text, im):
        if ticket >= 0:
            text += " Output only the next 1-4 ops or cancel/done. No full plan."
        super().ask(ticket, text, im)


class DeltaComposer(_Programs, VisionCallback):
    """One newline-terminated segment per request from a streaming SDK.

    A fresh request can begin during the last transit. Never splice incomplete
    output across requests. The caller supplies a bounded network timeout.
    """

    segment_size = SEGMENT_SIZE

    def __init__(self, generate):
        self.generate = generate
        super().__init__(self._first_record)

    def _first_record(self, task, turn, panel):
        stream = iter(
            self.generate(task, turn + " End the JSON with a newline.", panel)
        )
        record = ""
        try:
            for delta in stream:
                if not isinstance(delta, str) or len(delta) > 513:
                    raise ValueError("invalid delta")
                part, newline, tail = delta.partition("\n")
                record += part
                if len(record) > 512 or tail.strip():
                    raise ValueError("expected one bounded record")
                if newline:
                    break
            return record
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()


class RecoveryComposer(SegmentComposer):
    """Request a revised short segment after a failed or rejected movement."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.active_program = None
        self.failure = None
        self.bad_record = False

    def connect(self, task, epoch, log):
        self.active_program = self.failure = None
        self.bad_record = False
        super().connect(task, epoch, log)

    def claim(self, action):
        ops = super().claim(action)
        self.active_program = action.id, ops
        return ops

    def receipt(self, action_id, result, detail):
        if not self.active_program or self.active_program[0] != action_id:
            return
        _, ops = self.active_program
        self.active_program = None
        self.failure = None
        if result in ("failed", "rejected", "cancelled"):
            self.failure = ops, str(detail)[:140]

    def post(self, ev):
        if isinstance(ev, Command) and ev.epoch == self.epoch:
            try:
                ops = parse(ev.payload)
            except (ValueError, TypeError, RecursionError):
                ops = None
            failure = self.failure
            if ops and failure and failure[0] == ops and ops != (("match",),):
                self.log("repeat_rejected", ticket=ev.ticket)
                ev = replace(ev, payload="{}")
                self.bad_record = True
            elif ops is not None:
                self.bad_record = len(ops) > self.segment_size
        super().post(ev)

    def ask(self, ticket, text, im):
        if ticket >= 0:
            failure = self.failure
            if failure:
                ops, reason = failure
                text += (
                    f" Replan from current observation. Failed segment {ops!r}. "
                    f"Receipt: {reason}. Change the plan; do not repeat it."
                )
                self.log("replan_requested", ticket=ticket)
            if self.bad_record:
                text += ' Use {"action":"run","ops":[...]} with 1-4 valid operations.'
            text += (
                " For lifts allow extra clearance. After a collapsed grip reopen and recenter. "
                "For moving targets prepare the downstream arm open, pointing down at 70mm "
                "before match. Lead while there is time. Group cross with follow to descend, "
                "close and lift in sync. Reobserve after a missed crossing."
            )
        super().ask(ticket, text, im)
