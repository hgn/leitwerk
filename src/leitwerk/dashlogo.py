"""The optional project logo of the dashboard: read, sanitize, embed.

The page must stay self-contained and inert, so only SVG markup is accepted. Scripts, embedded
foreign content, animation elements, event handler attributes and every reference that leaves
the document are removed.
"""

from __future__ import annotations

import base64
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_BYTES = 256 * 1024
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
_DROP_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "audio",
    "video",
    "animate",
    "animatemotion",
    "animatetransform",
    "set",
    "image",
}


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def _clean(element: ET.Element) -> None:
    for child in list(element):
        if _local(child.tag) in _DROP_TAGS:
            element.remove(child)
        else:
            _clean(child)
    for key in list(element.attrib):
        value = element.attrib[key].strip().lower()
        name = _local(key)
        external = name == "href" and not value.startswith("#")
        unsafe_style = name == "style" and ("url(" in value or "@import" in value)
        if name.startswith("on") or external or unsafe_style or "javascript:" in value:
            del element.attrib[key]


def sanitize_svg(text: str) -> str:
    """Return inline-safe SVG markup, or an empty string when the text is not an SVG."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return ""
    if _local(root.tag) != "svg":
        return ""
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    _clean(root)
    if "viewBox" not in root.attrib:
        try:
            width = float(root.attrib.get("width", "").removesuffix("px"))
            height = float(root.attrib.get("height", "").removesuffix("px"))
        except ValueError:
            return ""
        root.set("viewBox", f"0 0 {width:g} {height:g}")
    for size in ("width", "height"):
        root.attrib.pop(size, None)
    root.set("class", "logo-svg")
    root.set("aria-hidden", "true")
    return ET.tostring(root, encoding="unicode")


def load_logo(repo_root: Path, relative: str) -> str:
    """Sanitized SVG of the configured logo; empty (the default square) when unusable."""
    if not relative:
        return ""
    root = repo_root.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > MAX_BYTES:
        print(
            f"dashboard: logo {relative} is missing, outside the repo or too big.", file=sys.stderr
        )
        return ""
    svg = sanitize_svg(path.read_text(encoding="utf-8", errors="replace"))
    if not svg:
        print(
            f"dashboard: logo {relative} is not a usable SVG, using the default.", file=sys.stderr
        )
    return svg


def favicon_link(svg: str) -> str:
    if not svg:
        return ""
    data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f'<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,{data}">'
