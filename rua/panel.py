# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


@lru_cache(None)
def font(sz):
    for path in (
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(path).is_file():
            return ImageFont.truetype(path, sz)
    return ImageFont.load_default(size=sz)


@dataclass(frozen=True)
class Region:
    key: str
    rect: tuple
    cam: str | None = None
    shape: tuple | None = None

    def map(self, x, y):
        l, t, r, b = self.rect
        if not (l <= x < r and t <= y < b):
            return None
        if self.cam is None:
            return self.key, None, None
        w, h = self.shape
        return (
            self.key,
            self.cam,
            (
                min(w - 1, int((x + 0.5 - l) * w / (r - l))),
                min(h - 1, int((y + 0.5 - t) * h / (b - t))),
            ),
        )


def resolve(regions, x, y):
    if type(x) != int or type(y) != int:
        return None
    for reg in regions:
        res = reg.map(x, y)
        if res:
            return res
    return None


def board(profile, obs, phase, step, last, *, predicting=False):
    im = Image.new("RGB", (1280, 720), "#0d1824")
    g = ImageDraw.Draw(im)

    def text(x, y, v, sz=17, c="#e1eef7", w=430):
        v = str(v).replace("\n", " ")
        f = font(sz)
        if g.textlength(v, font=f) > w:
            v = v[:88]
            while v and g.textlength(v + "...", font=f) > w:
                v = v[:-1]
            v += "..."
        g.text((x, y), v, font=f, fill=c, anchor="lm")

    text(
        16,
        27,
        "RUA   /   "
        + ("READY NEXT" if predicting and phase == "READY" else phase)
        + "   "
        + str(step),
        22,
        "#85e8c7" if phase == "READY" else "#ffbf6e",
        340,
    )
    text(370, 27, obs.status, 17, w=601)
    text(1000, 27, "Frame " + str(obs.seq), 17, "#88b9da", 240)
    zones = []
    n = len(profile.cameras)
    slots = (
        [(12, 84, 948, 639)]
        if n == 1
        else [(12, 84, 633, 642), (646, 84, 952, 361), (646, 391, 952, 644)]
    )
    for name, box in zip(profile.cameras, slots):
        img = obs.images[name]
        l, t, r, b = box
        w, h = img.size
        s = min((r - l) / w, (b - t) / h)
        ww = max(1, round(w * s))
        hh = max(1, round(h * s))
        x = l + (r - l - ww) // 2
        y = t + (b - t - hh) // 2
        text(
            l,
            t - 15,
            name.upper() + ("    /    POINT" if name in profile.clickable else ""),
            15,
            "#a5c6e4",
            r - l,
        )
        im.paste(img.resize((ww, hh), Image.Resampling.BILINEAR), (x, y))
        if phase == "READY" and name in profile.clickable:
            zones.append(Region("point", (x, y, x + ww, y + hh), name, (w, h)))
    if n == 2:
        text(652, 418, "LAST RECEIPT", 15, "#94b1cd", 280)
        text(652, 451, last, 16, w=285)
        text(652, 502, "Control is asynchronous", 16, "#94b1cd", 289)
    if profile.direct:
        text(970, 100, "ACTION API", 20, "#85e8c7", 282)
        text(970, 143, "One JSON command", 18, w=290)
        text(970, 178, "per READY request", 18, w=290)
        text(14, 682, "Feedback    " + last, 17, "#b0d6f0", 1230)
        return im, []
    buttons = [(c.name, c.label) for c in profile.controls] + [("done", "Finish task")]
    for i, (key, label) in enumerate(buttons):
        t = 66 + i * 60
        rect = (970, t, 1263, t + 51)
        enabled = phase == "READY"
        color = ("#254d6d" if key != "done" else "#27594e") if enabled else "#1c2b39"
        g.rounded_rectangle(
            rect, 9, fill=color, outline="#477896" if enabled else "#283a49"
        )
        text(985, t + 25, label, 18, "#fff" if enabled else "#70879b", 268)
        if enabled:
            zones.append(Region(key, rect))
    if phase == "MOVING" or predicting:
        rect = (970, 616, 1263, 677)
        g.rounded_rectangle(rect, 10, fill="#aa4c39")
        text(994, 646, "Cancel motion", 20)
        zones.append(Region("cancel", rect))
    else:
        text(974, 649, "One click per READY", 17, "#9ec5db", 285)
    text(14, 682, "Feedback    " + last, 17, "#b0d6f0", 925)
    return im, zones
