#!/usr/bin/env python3
"""Fast structural checks for the static Consensus Radar app."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import struct
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class AppParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.inline_scripts: list[str] = []
        self._in_inline_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.append(str(values["id"]))
        if tag == "script" and not values.get("src"):
            self._in_inline_script = True
            self.inline_scripts.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_inline_script = False

    def handle_data(self, data: str) -> None:
        if self._in_inline_script and self.inline_scripts:
            self.inline_scripts[-1] += data


def check_javascript(source: str, name: str) -> None:
    with tempfile.TemporaryDirectory(prefix="cr-js-check-") as temp_dir:
        path = Path(temp_dir) / name
        path.write_text(source, encoding="utf-8")
        result = subprocess.run(
            ["node", "--check", str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise SystemExit(result.stderr or f"node --check failed for {name}")


def main() -> None:
    html_path = ROOT / "index.html"
    html = html_path.read_text(encoding="utf-8")
    parser = AppParser()
    parser.feed(html)
    duplicates = sorted({item for item in parser.ids if parser.ids.count(item) > 1})
    if duplicates:
        raise SystemExit(f"duplicate HTML ids: {', '.join(duplicates)}")

    data = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
    if not isinstance(data.get("cards"), list) or not data["cards"]:
        raise SystemExit("data.json must contain at least one card")
    symbols = [card.get("symbol") for card in data["cards"]]
    if len(symbols) != len(set(symbols)):
        raise SystemExit("data.json contains duplicate card symbols")
    if not isinstance(data.get("episodes"), list):
        raise SystemExit("data.json episodes must be an array")
    for creator in data.get("creators", []):
        if not isinstance(creator.get("telegramBrief"), str) or not creator["telegramBrief"].strip():
            raise SystemExit("each creator must have a concise telegramBrief")

    for icon in manifest.get("icons", []):
        source = Path(str(icon.get("src", "")).removeprefix("./"))
        if source.is_absolute() or ".." in source.parts or not (ROOT / source).is_file():
            raise SystemExit(f"missing or unsafe PWA icon path: {icon.get('src')}")
    if manifest.get("theme_color") != "#0d253b" or manifest.get("background_color") != "#e8e8e4":
        raise SystemExit("PWA theme colors do not match the light PRStK palette")
    if manifest.get("orientation") != "any":
        raise SystemExit("PWA must allow portrait and landscape orientation")

    required = [
        "assets/brand-prstk.png",
        "assets/brand-dinv.png",
        "assets/cr-mark.svg",
        "assets/cr-logo-full.svg",
        "assets/cr-app-icon.svg",
        "assets/cr-icon-192.png",
        "assets/cr-icon-512.png",
        "assets/cr-maskable-512.png",
        "assets/apple-touch-icon.png",
        "assets/favicon.svg",
        "assets/favicon.ico",
        "watchlist.js",
        "manifest.webmanifest",
    ]
    missing = [name for name in required if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit(f"missing app resources: {', '.join(missing)}")
    expected_pngs = {
        "assets/cr-icon-192.png": (192, 192),
        "assets/cr-icon-512.png": (512, 512),
        "assets/cr-maskable-512.png": (512, 512),
        "assets/apple-touch-icon.png": (180, 180),
        "assets/cr-app-icon.png": (512, 512),
    }
    for name, dimensions in expected_pngs.items():
        image = (ROOT / name).read_bytes()
        if not image.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10))) or len(image) < 24:
            raise SystemExit(f"invalid PNG icon: {name}")
        if struct.unpack(">II", image[16:24]) != dimensions:
            raise SystemExit(f"unexpected PNG dimensions: {name}")
    favicon = (ROOT / "assets/favicon.ico").read_bytes()
    if not favicon.startswith(bytes((0, 0, 1, 0))) or len(favicon) < 22:
        raise SystemExit("invalid favicon.ico")
    if "<path" not in (ROOT / "assets/cr-mark.svg").read_text(encoding="utf-8") or "<path" not in (ROOT / "assets/cr-logo-full.svg").read_text(encoding="utf-8"):
        raise SystemExit("CR logo assets must use vector paths")
    for logo_name in ("assets/cr-mark.svg", "assets/cr-logo-full.svg", "assets/cr-app-icon.svg", "assets/favicon.svg"):
        logo = (ROOT / logo_name).read_text(encoding="utf-8")
        if "<text" in logo or "font-family" in logo:
            raise SystemExit(f"{logo_name} must not depend on device fonts")
        if "<path" not in logo:
            raise SystemExit(f"{logo_name} must be drawn as a vector path")
    if not parser.inline_scripts:
        raise SystemExit("index.html has no app script")
    if not all(item in html for item in ("PRStK", "D.inv", "CR", "Consensus Radar", "返回 Detector")):
        raise SystemExit("brand lockup or return-to-Detector link is incomplete")
    if any(item in html for item in ("Telegram Mini App", "PRStK LAB · D.INV", "bottom-nav")):
        raise SystemExit("redundant header text or fixed duplicate navigation remains")
    if "color-scheme:light" not in html or "overflow-x:hidden" in html:
        raise SystemExit("light theme or overflow-safe responsive layout is missing")
    if len(re.findall(r"@media", html)) < 4:
        raise SystemExit("responsive layout breakpoints are missing")

    watchlist = (ROOT / "watchlist.js").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    updater = (ROOT / "scripts" / "update_prices.py").read_text(encoding="utf-8")
    if "CloudStorage" not in watchlist or "initDataUnsafe" in watchlist or 'typeof tg.initData === "string"' not in watchlist or 'isVersionAtLeast("6.9")' not in watchlist:
        raise SystemExit("Telegram watchlist must use CloudStorage without trusting unsigned identity data")
    cloud_key = re.search(r'const key = "([^"]+)";', watchlist)
    if not cloud_key or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cloud_key.group(1)):
        raise SystemExit("Telegram CloudStorage key contains invalid characters")
    if "cloudTimeoutMs" not in watchlist or "writeRevision" not in watchlist or "importLegacy" not in watchlist:
        raise SystemExit("Telegram sync timeouts, write ordering, or explicit migration are missing")
    if "consensus-radar-" not in worker or "DATA_CACHE" not in worker:
        raise SystemExit("service worker cache names must be isolated to Consensus Radar")
    if 'meta["pricesUpdatedAt"]' not in updater or 'meta["updatedAt"] =' in updater:
        raise SystemExit("price refresh must have a separate timestamp from content updates")

    for index, source in enumerate(parser.inline_scripts):
        check_javascript(source, f"inline-{index}.js")
    check_javascript(watchlist, "watchlist.js")
    check_javascript(worker, "sw.js")
    print(
        f"validated {len(data['cards'])} cards, {len(data['episodes'])} episodes, "
        "PWA assets, HTML ids, responsive CSS, Telegram sync, and JavaScript syntax"
    )


if __name__ == "__main__":
    main()
