"""Selector resolver — har field ke multiple fallbacks, jo pehle mile wahi.

Config me `selectors:` block hai. Yahan sab helper functions hain jo
"try each, return first visible" karte hain. Isse ek site ka markup
badal jaye to script nahi tooti — bas config me naya selector add karo.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from playwright.async_api import Locator, Page

from . import logger

log = logger.get("select")


def _list(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [raw]
    return [str(x) for x in raw]


async def find(page: Page, selectors, timeout: float = 5000) -> Locator | None:
    """Pehla visible match. None = kuch nahi mila."""
    sels = _list(selectors)
    if not sels:
        return None

    per = max(600, int(timeout / max(len(sels), 1)))
    for sel in sels:
        try:
            loc = page.locator(sel).first
            await loc.wait_for(state="visible", timeout=per)
            return loc
        except Exception:  # noqa: BLE001
            continue
    return None


async def find_any(page: Page, groups, timeout: float = 5000) -> Locator | None:
    """groups = list of selector-lists (kis field ka pata nahi ho to)."""
    for g in groups:
        loc = await find(page, g, timeout=timeout)
        if loc:
            return loc
    return None


async def exists(page: Page, selectors, timeout: float = 1200) -> bool:
    return await find(page, selectors, timeout=timeout) is not None


async def click(page: Page, selectors, human=None, timeout: float = 8000) -> bool:
    loc = await find(page, selectors, timeout=timeout)
    if not loc:
        return False
    try:
        await loc.scroll_into_view_if_needed()
        await asyncio.sleep(0.2)
        await loc.click(timeout=timeout)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("click fail (%s): %s", selectors, e)
        return False


async def fill(page: Page, selectors, value: str, human=None,
               timeout: float = 5000) -> bool:
    loc = await find(page, selectors, timeout=timeout)
    if not loc:
        return False
    try:
        if human:
            await human.type_into(page, selectors[0] if isinstance(selectors, list)
                                  else selectors, value)
        else:
            await loc.fill(value)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("fill fail (%s): %s", selectors, e)
        try:
            await loc.fill(value)
            return True
        except Exception:  # noqa: BLE001
            return False


# ------------------------------------------------------------- probing
PROBE_JS = r"""
() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none'
           && s.visibility !== 'hidden' && s.opacity !== '0';
  };

  const inputs = [...document.querySelectorAll('input, textarea, select')]
    .filter(vis)
    .map((el, i) => ({
      i,
      tag: el.tagName.toLowerCase(),
      type: el.type || '',
      name: el.name || '',
      id: el.id || '',
      placeholder: el.placeholder || '',
      autocomplete: el.autocomplete || '',
      ariaLabel: el.getAttribute('aria-label') || '',
      required: el.required,
      selector: el.id ? `#${CSS.escape(el.id)}`
                : el.name ? `${el.tagName.toLowerCase()}[name="${el.name}"]`
                : `${el.tagName.toLowerCase()}:nth-of-type(${i+1})`,
    }));

  const buttons = [...document.querySelectorAll('button, [role="button"], input[type="submit"], a[href]')]
    .filter(vis)
    .map((el, i) => ({
      i,
      tag: el.tagName.toLowerCase(),
      text: (el.innerText || el.value || '').trim().slice(0, 60),
      type: el.type || '',
      href: el.getAttribute('href') || '',
      selector: el.id ? `#${CSS.escape(el.id)}`
                : (el.innerText || '').trim()
                  ? `${el.tagName.toLowerCase()}:has-text("${(el.innerText||'').trim().slice(0,40).replace(/"/g,'\\"')}")`
                  : `${el.tagName.toLowerCase()}:nth-of-type(${i+1})`,
    }));

  const iframes = [...document.querySelectorAll('iframe')].map(f => f.src).filter(Boolean);

  return {
    url: location.href,
    title: document.title,
    inputs,
    buttons,
    iframes,
    hasPassword: !!document.querySelector('input[type="password"]'),
    bodyLen: document.body ? document.body.innerText.length : 0,
    bodyHead: document.body ? document.body.innerText.slice(0, 600) : '',
  };
}
"""


async def probe(page: Page) -> dict:
    """Page ka poora structure dump karo — selector fix karne ke liye."""
    try:
        return await page.evaluate(PROBE_JS)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def pretty(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# --------------------------------------------------------- cloudflare
CF_MARKERS = [
    "just a moment",
    "checking your browser",
    "cf-challenge",
    "challenge-platform",
    "attention required",
    "verify you are human",
    "enable javascript and cookies",
]


async def is_cloudflare_block(page: Page) -> bool:
    try:
        title = (await page.title()).lower()
        body = (await page.evaluate(
            "() => document.body ? document.body.innerText.slice(0,1500) : ''")).lower()
        html = (await page.content())[:4000].lower()
        blob = f"{title} {body} {html}"
        return any(m in blob for m in CF_MARKERS)
    except Exception:  # noqa: BLE001
        return False


async def wait_cloudflare_clear(page: Page, limit: int = 120) -> bool:
    """Cloudflare JS challenge khud clear ho jaye to wait karo."""
    for _ in range(limit // 2):
        if not await is_cloudflare_block(page):
            return True
        await asyncio.sleep(2)
    log.warning("cloudflare challenge clear nahi hua (%ss)", limit)
    return False
