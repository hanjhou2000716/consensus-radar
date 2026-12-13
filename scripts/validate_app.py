#!/usr/bin/env python3
"""Fast structural checks for the static Consensus Radar app."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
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

    for icon in manifest.get("icons", []):
        source = Path(str(icon.get("src", "")).removeprefix("./"))
        if source.is_absolute() or ".." in source.parts or not (ROOT / source).is_file():
            raise SystemExit(f"missing or unsafe PWA icon path: {icon.get('src')}")

    required = [
        "assets/brand-prstk.png",
        "assets/brand-dinv.png",
        "assets/cr-mark.svg",
        "watchlist.js",
        "manifest.webmanifest",
    ]
    missing = [name for name in required if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit(f"missing app resources: {', '.join(missing)}")
    if not parser.inline_scripts:
        raise SystemExit("index.html has no app script")
    if not all(item in html for item in ("PRStK", "D.inv", "CR", "Consensus Radar")):
        raise SystemExit("brand lockup is incomplete")
    if len(re.findall(r"@media", html)) < 2:
        raise SystemExit("responsive layout breakpoints are missing")

    watchlist = (ROOT / "watchlist.js").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    updater = (ROOT / "scripts" / "update_prices.py").read_text(encoding="utf-8")
    if "CloudStorage" not in watchlist or "initDataUnsafe" in watchlist:
        raise SystemExit("Telegram watchlist must use CloudStorage without trusting unsigned identity data")
    cloud_key = re.search(r'const key = "([^"]+)";', watchlist)
    if not cloud_key or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cloud_key.group(1)):
        raise SystemExit("Telegram CloudStorage key contains invalid characters")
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
