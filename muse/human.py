"""Human-like interaction — typing rhythm, mouse curve, thinking pauses.

Playwright ka default `fill()` instant hota hai. Cloudflare/anti-bot ye pakadta
hai. Yahan sab kuch insaan jaisa slow + random hai.
"""

from __future__ import annotations

import asyncio
import math
import random


class Human:
    def __init__(self, cfg) -> None:
        h = cfg.get("human", {})
        self.type_min = int(h.get("type_min_delay", 45))
        self.type_max = int(h.get("type_max_delay", 160))
        self.mouse_min = int(h.get("mouse_steps_min", 12))
        self.mouse_max = int(h.get("mouse_steps_max", 38))
        self.think_min = int(h.get("think_min", 800))
        self.think_max = int(h.get("think_max", 2600))
        self.scroll_prob = float(h.get("scroll_probability", 0.35))
        pre = h.get("pre_submit_pause", [1500, 4000])
        self.pre_submit = (int(pre[0]), int(pre[1]))

    # ------------------------------------------------------------ misc
    @staticmethod
    async def sleep(lo: float, hi: float) -> None:
        await asyncio.sleep(random.uniform(lo, hi))

    async def think(self, scale: float = 1.0) -> None:
        await asyncio.sleep(random.uniform(self.think_min, self.think_max) / 1000 * scale)

    async def pause(self, lo: float = 0.4, hi: float = 1.6) -> None:
        await asyncio.sleep(random.uniform(lo, hi))

    # ---------------------------------------------------------- mouse
    async def move_to(self, page, x: int, y: int) -> None:
        """Bezier-ish curve — seedha line nahi."""
        vp = page.viewport_size or {"width": 1440, "height": 900}
        sx, sy = random.randint(0, vp["width"] // 2), random.randint(0, vp["height"] // 2)

        c1 = (sx + random.randint(-200, 200), sy + random.randint(-150, 150))
        c2 = (x + random.randint(-200, 200), y + random.randint(-150, 150))
        steps = random.randint(self.mouse_min, self.mouse_max)

        for i in range(steps + 1):
            t = i / steps
            mt = 1 - t
            px = int(mt**3 * sx + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * x)
            py = int(mt**3 * sy + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * y)
            await page.mouse.move(px, py)
            await asyncio.sleep(random.uniform(0.004, 0.018))

    async def click(self, page, selector: str) -> None:
        el = page.locator(selector).first
        box = await el.bounding_box()
        if box:
            tx = int(box["x"] + box["width"] * random.uniform(0.25, 0.75))
            ty = int(box["y"] + box["height"] * random.uniform(0.25, 0.75))
            await self.move_to(page, tx, ty)
            await asyncio.sleep(random.uniform(0.08, 0.28))
        await el.click()

    # --------------------------------------------------------- typing
    async def type_into(self, page, selector: str, text: str, clear: bool = True) -> None:
        el = page.locator(selector).first
        await el.scroll_into_view_if_needed()
        await el.click()
        await asyncio.sleep(random.uniform(0.15, 0.5))

        if clear:
            await el.press("Control+A")
            await asyncio.sleep(random.uniform(0.05, 0.15))
            await el.press("Backspace")

        for ch in text:
            await page.keyboard.type(ch, delay=0)
            # har char ke baad chhota random jitter + kabhi-kabhi micro-pause
            await asyncio.sleep(random.uniform(self.type_min, self.type_max) / 1000)
            if random.random() < 0.03:
                await asyncio.sleep(random.uniform(0.15, 0.6))

    async def scroll_page(self, page) -> None:
        if random.random() > self.scroll_prob:
            return
        delta = random.choice([120, 180, 240, -120, -180])
        await page.mouse.wheel(0, delta)
        await asyncio.sleep(random.uniform(0.4, 1.3))

    async def before_submit(self, page) -> None:
        """Submit se pehle insaan jaisa jhingalna."""
        await self.scroll_page(page)
        await asyncio.sleep(random.uniform(*self.pre_submit) / 1000)

    # ----------------------------------------------------- math utils
    @staticmethod
    def _jitter(value: float, pct: float = 0.12) -> float:
        return value * (1 + random.uniform(-pct, pct))


__all__ = ["Human", "math"]
