# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Optional Skydive backend for bounded simulation programs."""

from rua import Control, Profile, Skydive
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


class Composer(Skydive):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.programs = {}

    def connect(self, task, epoch, log):
        self.programs.clear()
        super().connect(task, epoch, log)

    def post(self, ev):
        if isinstance(ev, Command):
            try:
                ops = parse(ev.payload)
            except (ValueError, TypeError, RecursionError):
                # Policy still validates cancel and done. No executable payload
                # is stored on a parse error.
                pass
            else:
                key = (ev.epoch, ev.ticket)
                if key in self.programs:
                    return
                self.programs[key] = ops
                self.log("program_received", epoch=ev.epoch, ticket=ev.ticket, ops=ops)
                ev = Command(ev.epoch, ev.at, {"action": "run"}, ev.ticket)
        super().post(ev)

    def claim(self, action):
        if action.name != "run" or action.epoch != self.epoch:
            raise ValueError("not a current program")
        ticket = int(action.id.rsplit("-", 1)[1])
        ops = self.programs.pop((action.epoch, ticket), None)
        if not ops:
            raise ValueError("missing or already claimed program")
        return ops
