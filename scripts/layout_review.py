#!/usr/bin/env python3
"""Validate prepared layout alternatives and package a portable choice board.

This tool never selects layouts or rewrites slide text. Its HTML checks enforce
static, self-contained previews; visual and semantic review still belongs to the
author and the user. No third-party Python modules are needed.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
from datetime import datetime
import hashlib
import html
import subprocess
import uuid
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import re
import sys
import unicodedata


SKILL_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = SKILL_ROOT / "templates/layout-choice-site"
KINDS = {"library", "figma", "mixed"}
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class ReviewError(ValueError):
    """An actionable input or integrity error, suitable for CLI output."""


def require(condition, message):
    if not condition:
        raise ReviewError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_json(path):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result
    try:
        data = path.read_bytes()
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReviewError(f"Cannot read JSON {path}: {exc}") from exc
    require(isinstance(value, dict), f"JSON object required: {path}")
    return value, data


def safe_path(root, relative, label, *, must_exist=True):
    require(isinstance(relative, str) and relative.strip(), f"{label}: relative path required")
    path = PurePosixPath(relative)
    require(not path.is_absolute() and "\\" not in relative and ":" not in relative
            and not any(part in {"..", "."} for part in relative.split("/"))
            and not any(ord(c) < 32 for c in relative), f"{label}: unsafe path {relative!r}")
    resolved_root = root.resolve()
    result = (resolved_root / relative).resolve()
    require(result.is_relative_to(resolved_root), f"{label}: path escapes root: {relative}")
    if must_exist:
        require(result.is_file(), f"{label}: file path does not exist: {relative}")
    return result


def nonempty_string(value, label):
    require(isinstance(value, str) and bool(value.strip()), f"{label}: nonempty string required")
    return value


def identifier(value, label):
    require(isinstance(value, str) and bool(ID_RE.fullmatch(value)), f"{label}: invalid id")
    require(value not in {"__proto__", "constructor", "prototype"}, f"{label}: reserved id")
    return value


def tokens(text):
    return Counter(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold(), re.UNICODE))


def contains_tokens(required_text, actual_text, label):
    expected = tokens(required_text)
    require(bool(expected), f"{label}: text must contain words or numbers")
    missing = expected - tokens(actual_text)
    require(not missing, f"{label}: missing original text tokens: {', '.join(missing.keys())}")


def css_unescape(text):
    # Decode CSS escapes before checking dependencies and hidden content.
    return re.sub(r"\\([0-9a-fA-F]{1,6})\s?|\\(.)",
                  lambda m: chr(int(m[1], 16)) if m[1] and int(m[1], 16) <= 0x10ffff else (m[2] or ""), text)


def validate_css(text):
    css = re.sub(r"/\*.*?\*/", "", css_unescape(text), flags=re.S).lower()
    require(not re.search(r"@import\b|@font-face\b|expression\s*\(|-moz-binding\s*:|javascript\s*:", css),
            "preview: CSS must be static and self-contained")
    for match in re.finditer(r"url\s*\(\s*(['\"]?)(.*?)\1\s*\)", css, re.S):
        require(bool(re.fullmatch(r"data:image/(?:png|jpeg|jpg|gif|webp|avif);base64,[a-z0-9+/=\s]+", match[2])),
                "preview: external CSS resource is not allowed")


def hidden_css(text):
    # A static parser cannot prove arbitrary geometry visible. Known hiding rules
    # disqualify text on affected nodes, while empty clipped shapes remain legal.
    css = re.sub(r"/\*.*?\*/", "", css_unescape(text), flags=re.S).lower()
    zero = r"(?:0(?:\.0*)?|\.0+)(?:[a-z%]*)"
    hidden = (r"(?:display\s*:\s*none\b|visibility\s*:\s*(?:hidden|collapse)\b|"
              r"content-visibility\s*:\s*hidden\b|(?:opacity|font-size)\s*:\s*" + zero + r"(?:\s*[;}]|\s*!important)|"
              r"(?:^|[;{])\s*(?:color|fill|-webkit-text-fill-color)\s*:\s*transparent\b|"
              r"clip(?:-path)?\s*:|text-indent\s*:\s*-|transform\s*:\s*scale\(\s*0\s*\))")
    transparent_color = re.search(r"(?:color|fill|-webkit-text-fill-color)\s*:\s*(?:rgba|hsla)\([^)]*[,/]\s*" + zero + r"\s*\)", css)
    zero_box = re.search(r"(?:height|width|max-height|max-width)\s*:\s*" + zero + r"(?:\s*[;}]|\s*!important)", css + ";")
    clipped_box = zero_box and re.search(r"overflow(?:-[xy])?\s*:\s*(?:hidden|clip)\b", css)
    return bool(re.search(hidden, css + ";") or transparent_color or clipped_box or re.search(
        r"(?:display|visibility|opacity|font-size|content-visibility)\s*:\s*var\(", css))


def selector_matches(selector, node):
    """Match ordinary tag/class/id descendant selectors; unknown selectors fail closed."""
    selector = selector.strip()
    if not re.fullmatch(r"[\w.*#\-\s>]+", selector):
        return True
    parts = re.split(r"\s+", selector.replace(">", " > "))

    def simple(part, candidate):
        if candidate is None:
            return False
        tag, attrs, _ = candidate
        names = re.findall(r"[.#]?[\w-]+|\*", part)
        return all((name == "*" or (name.startswith(".") and name[1:] in attrs.get("class", "").split())
                    or (name.startswith("#") and name[1:] == attrs.get("id"))
                    or (not name.startswith((".", "#")) and name == tag)) for name in names)

    current = node
    if not parts or not simple(parts[-1], current):
        return False
    index = len(parts) - 2
    while index >= 0:
        if parts[index] == ">":
            index -= 1
            current = current[2] if current else None
            if index < 0 or not simple(parts[index], current):
                return False
        else:
            current = current[2] if current else None
            while current and not simple(parts[index], current):
                current = current[2]
            if current is None:
                return False
        index -= 1
    return True


class StaticPreviewParser(HTMLParser):
    """Extract text that can be visible without executing code or fetching files."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    NON_TEXT = {"head", "title", "style", "template", "noscript", "metadata", "desc"}
    FORBIDDEN = {"script", "iframe", "frame", "frameset", "object", "embed", "base", "link", "form", "input", "button", "textarea", "select", "canvas", "animate", "set"}
    BLOCK = {"html", "body", "div", "p", "h1", "h2", "h3", "h4", "h5", "h6", "main", "section", "article", "header", "footer", "aside", "li", "ul", "ol", "table", "td", "th", "tr", "figcaption", "br", "hr", "svg", "text"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.text_nodes = []
        self.styles = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        require(tag not in self.FORBIDDEN, f"preview: dynamic or dependent element <{tag}> is not allowed")
        require(len(attrs) == len({key.lower() for key, _ in attrs}), "preview: duplicate HTML attributes are not supported")
        attrs = {k.lower(): v or "" for k, v in attrs}
        require(not any(k.startswith("on") for k in attrs), "preview: script event attributes are not allowed")
        require("srcdoc" not in attrs, "preview: nested documents are not allowed")
        require(not (tag == "meta" and attrs.get("http-equiv", "").lower() == "refresh"), "preview: refresh is not allowed")
        for key in ("src", "poster", "href", "xlink:href", "srcset", "background"):
            if key in attrs:
                value = attrs[key].strip()
                allow = value.startswith("#") or bool(re.fullmatch(
                    r"data:image/(?:png|jpeg|jpg|gif|webp|avif);base64,[A-Za-z0-9+/=\s]+", value))
                require(allow and key != "srcset", f"preview: external resource {key} is not allowed")
        if "style" in attrs:
            validate_css(attrs["style"] + ";")
        if tag in self.BLOCK:
            self.text_nodes.append((" ", self.stack[-1] if self.stack else None))
        if tag not in self.VOID:
            self.stack.append((tag, attrs, self.stack[-1] if self.stack else None))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.BLOCK:
            self.text_nodes.append((" ", self.stack[-1] if self.stack else None))
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if any(node[0] == "style" for node in self.stack):
            self.styles.append(data)
        else:
            self.text_nodes.append((data, self.stack[-1] if self.stack else None))

    def visible_text(self, copy_blocks=None, label=""):
        css = re.sub(r"/\*.*?\*/", "", css_unescape("\n".join(self.styles)), flags=re.S)
        hidden_selectors = []
        for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            if hidden_css(match[2]):
                hidden_selectors.extend(match[1].strip().split(","))
        visible = []
        groups = {}
        for text, node in self.text_nodes:
            current, hidden = node, False
            while current:
                tag, attrs, _ = current
                presentation_css = ";".join(key + ":" + attrs[key] for key in ("opacity", "font-size", "visibility", "display") if key in attrs)
                if (tag in self.NON_TEXT or "hidden" in attrs or "inert" in attrs
                        or attrs.get("aria-hidden", "").lower() == "true"
                        or (tag == "details" and "open" not in attrs)
                        or hidden_css(attrs.get("style", ""))
                        or hidden_css(presentation_css)
                        or any(selector_matches(selector, current) for selector in hidden_selectors)):
                    hidden = True
                    break
                current = current[2]
            if not hidden:
                visible.append(text)
                if copy_blocks is not None:
                    block = node
                    while block and block[0] not in {"h1", "h2", "h3", "h4", "p", "li", "td", "th", "div", "text", "figcaption", "body"}:
                        block = block[2]
                    groups.setdefault(id(block), []).append(text)
        if copy_blocks is not None:
            copy_blocks.extend([label, "".join(parts)] for parts in groups.values())
        return "".join(visible)


def validate_preview(data, text, label, copy_blocks=None, title=None):
    try:
        markup = data.decode("utf-8")
    except UnicodeError as exc:
        raise ReviewError(f"{label}: preview must be UTF-8 HTML") from exc
    parser = StaticPreviewParser()
    try:
        parser.feed(markup)
        parser.close()
    except (ValueError, AssertionError) as exc:
        raise ReviewError(f"{label}: {exc}") from exc
    validate_css("\n".join(parser.styles))
    visible = parser.visible_text(copy_blocks, label)
    contains_tokens(text, visible, f"{label} visible text")
    if title:
        normalize = lambda value: " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        require(normalize(title) in normalize(visible), f"{label}: approved title missing from visible text")
    return visible


def image_mime(path, data):
    suffix = path.suffix.lower()
    if suffix == ".png" and len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        require(int.from_bytes(data[16:20], "big") > 0 and int.from_bytes(data[20:24], "big") > 0,
                "preview image must have nonzero dimensions")
        return "image/png"
    if suffix in {".jpg", ".jpeg"} and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise ReviewError("preview image must be a PNG or JPEG actual render")


def reject_original_reference(path, data, ids, sources, label):
    for source_id in ids:
        original = sources[source_id].get("preview")
        if not isinstance(original, str):
            continue
        try:
            original_path = safe_path(SKILL_ROOT, original, "library source preview path", must_exist=False)
        except ReviewError:
            continue
        require(path != original_path, f"{label}: source reference cannot replace a prepared preview")
        if original_path.is_file():
            require(sha256(data) != sha256(original_path.read_bytes()),
                    f"{label}: source reference bytes cannot replace an actual render")


def library_items(library):
    require(library.get("schemaVersion") == 1, "library schemaVersion must be 1")
    require(isinstance(library.get("items"), list), "library items must be an array")
    result = {}
    for item in library["items"]:
        require(isinstance(item, dict), "library item must be an object")
        key = nonempty_string(item.get("id"), "library source id")
        require(key not in result, f"duplicate library source id: {key}")
        result[key] = item
    return result


def validate_units(units, source_text, library, preview_root, *, frozen=False, selection=None):
    require(isinstance(units, list) and bool(units), "units must be a nonempty array")
    sources = library_items(library)
    copy_blocks = []
    seen_units = set()
    checked = []
    previews = {}
    for unit in units:
        require(isinstance(unit, dict), "unit must be an object")
        unit_id = identifier(unit.get("id"), "unit id")
        require(unit_id not in seen_units, f"duplicate unit id: {unit_id}")
        seen_units.add(unit_id)
        refs = unit.get("referenceIds")
        if selection:
            require(isinstance(refs, list) and refs and all(i in selection["referenceIds"] for i in refs),
                    f"unit {unit_id}: referenceIds must use selected references")
        title = nonempty_string(unit.get("title"), f"unit {unit_id} title")
        text = nonempty_string(unit.get("text"), f"unit {unit_id} text")
        contains_tokens(text, source_text, f"unit {unit_id} contentFile")
        variants = unit.get("variants")
        require(isinstance(variants, list) and len(variants) >= 3, f"unit {unit_id}: at least three variants required")
        seen_variants, seen_layouts, seen_hashes, kinds = set(), set(), set(), set()
        checked_variants = []
        for variant in variants:
            require(isinstance(variant, dict), f"unit {unit_id}: variant must be an object")
            variant_id = identifier(variant.get("id"), "variant id")
            require(variant_id not in seen_variants, f"duplicate variant id in {unit_id}: {variant_id}")
            seen_variants.add(variant_id)
            label = nonempty_string(variant.get("label"), f"variant {variant_id} label")
            layout = nonempty_string(variant.get("layoutKey"), f"variant {variant_id} layoutKey")
            require(layout not in seen_layouts, f"unit {unit_id}: different layoutKey values required")
            seen_layouts.add(layout)
            kind = variant.get("kind")
            require(isinstance(kind, str) and kind in KINDS, f"variant {variant_id}: invalid kind")
            kinds.add(kind)
            ids = variant.get("sourceIds")
            require(isinstance(ids, list) and bool(ids) and all(isinstance(s, str) for s in ids),
                    f"variant {variant_id}: sourceIds must be a nonempty string array")
            require(len(ids) == len(set(ids)), f"variant {variant_id}: duplicate source ids")
            collections = set()
            for source_id in ids:
                require(source_id in sources, f"variant {variant_id}: unknown source {source_id}")
                item = sources[source_id]
                require(item.get("status") == "reference", f"variant {variant_id}: source {source_id} is not active")
                collections.add(item.get("collection"))
            if selection:
                for family in collections:
                    anchors = {ref for ref in refs if sources.get(ref, {}).get("collection") == family}
                    require(not anchors or anchors.intersection(ids),
                            f"variant {variant_id}: use a selected source from {family}")
            expected = {"templates"} if kind == "library" else {"figma"} if kind == "figma" else {"templates", "figma"}
            require(collections == expected, f"variant {variant_id}: source collections do not match kind {kind}")
            preview_path = safe_path(preview_root, variant.get("preview"), f"variant {variant_id} preview path")
            require(preview_path.suffix.lower() in {".html", ".htm"}, f"variant {variant_id}: HTML preview path required")
            data = preview_path.read_bytes()
            if not frozen:
                reject_original_reference(preview_path, data, ids, sources, f"variant {variant_id}")
            preview_hash = sha256(data)
            require(preview_hash not in seen_hashes, f"unit {unit_id}: different preview bytes required")
            seen_hashes.add(preview_hash)
            visible = validate_preview(data, text, f"unit {unit_id} variant {variant_id}",
                                       copy_blocks if selection else None, title if selection else None)
            if frozen:
                require(variant.get("previewHash") == preview_hash, f"variant {variant_id}: previewHash mismatch")
                preview_name = variant["preview"]
            else:
                preview_name = f"previews/{unit_id}/{variant_id}.html"
            previews[preview_name] = data
            checked_variant = {"id": variant_id, "label": label, "kind": kind, "sourceIds": ids,
                               "layoutKey": layout, "preview": preview_name, "previewHash": preview_hash}
            if selection and (not frozen or "visibleCopy" in variant):
                reviewed = " ".join(visible.split())
                if frozen:
                    require(reviewed == variant["visibleCopy"], f"variant {variant_id}: visibleCopy mismatch")
                checked_variant["visibleCopy"] = reviewed
            if "previewImage" in variant:
                image_path = safe_path(preview_root, variant["previewImage"], f"variant {variant_id} preview image path")
                image_data = image_path.read_bytes()
                image_mime(image_path, image_data)
                if not frozen:
                    reject_original_reference(image_path, image_data, ids, sources, f"variant {variant_id} image")
                image_hash = sha256(image_data)
                if frozen:
                    require(variant.get("previewImageHash") == image_hash, f"variant {variant_id}: previewImageHash mismatch")
                    image_name = variant["previewImage"]
                else:
                    image_name = f"previews/{unit_id}/{variant_id}{image_path.suffix.lower()}"
                checked_variant.update(previewImage=image_name, previewImageHash=image_hash)
                previews[image_name] = image_data
            else:
                require("previewImageHash" not in variant, f"variant {variant_id}: preview image path required for previewImageHash")
            checked_variants.append(checked_variant)
        require(kinds == KINDS, f"unit {unit_id}: library, figma and mixed variants are required")
        result = {"id": unit_id, "title": title, "text": text, "variants": checked_variants}
        if selection:
            result.update(referenceIds=refs, referenceUse=nonempty_string(unit.get("referenceUse"), "referenceUse"))
            copy_blocks.extend([(unit_id + " title", title), (unit_id, text)])
        checked.append(result)
    if selection:
        used = {ref for unit in checked for ref in unit["referenceIds"]}
        require(used == set(selection["referenceIds"]), "every selected reference must be used on a slide")
        node_gate("copy", preview_root, copy_blocks)
    return checked, previews


def board_id(manifest):
    payload = {key: value for key, value in manifest.items() if key != "boardId"}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "layout-" + sha256(canonical)


def embedded_json(value):
    # HTML's script parser sees closing tags even in JSON strings.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def reference_options(project, ids, pages):
    """Show original pages without reading the brief, slide spec or authored copy."""
    project = Path(project).resolve()
    library_file = "data/approved-library.json"
    local = safe_path(project, library_file, "library", must_exist=False)
    if not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes((SKILL_ROOT / "reference/curated-library/catalog.json").read_bytes())
    library, library_bytes = read_json(local)
    sources = library_items(library)
    entries = []
    for key in ids:
        item = sources.get(key)
        require(item and item.get("status") == "reference", f"inactive or unknown reference: {key}")
        image = safe_path(SKILL_ROOT, item.get("preview"), "original preview")
        entries.append(({"id": key, "title": item["title"]}, image))
    for page in pages:
        label, _, filename = page.partition("=")
        require(label.strip() and filename, "--page requires a title and a project image: TITLE=FILE")
        image = safe_path(project, filename, "source page")
        key = "page-" + sha256(filename.encode())[:12]
        entries.append(({"id": key, "title": label, "file": filename}, image))
    require(entries and len({item["id"] for item, _ in entries}) == len(entries), "choose distinct originals")
    cards = []
    for item, image in entries:
        data = image.read_bytes()
        uri = "data:" + image_mime(image, data) + ";base64," + base64.b64encode(data).decode()
        item["imageHash"] = sha256(data)
        key, title = html.escape(item["id"], quote=True), html.escape(item["title"])
        cards.append(f'<label><img alt="{title}" src="{uri}"><input type="checkbox" value="{key}"> {title} ({key})</label>')
    offer_file = safe_path(project, "data/reference-offer.json", "reference offer", must_exist=False)
    board = safe_path(project, "out/reference-options.html", "reference board", must_exist=False)
    # Preserve the identity of this project on retry. A different shortlist changes its hash.
    project_id = read_json(offer_file)[0]["projectId"] if offer_file.exists() else str(uuid.uuid4())
    offer = json_bytes({"schemaVersion": 1, "projectId": project_id, "libraryFile": library_file,
                        "libraryHash": sha256(library_bytes), "options": [item for item, _ in entries]})
    template = (TEMPLATE_ROOT / "references.html").read_text(encoding="utf-8")
    page = template.replace("__OFFER_HASH__", sha256(offer)).replace("__REFERENCE_CARDS__", "".join(cards))
    board.parent.mkdir(parents=True, exist_ok=True)
    board.write_text(page, encoding="utf-8")
    offer_file.write_bytes(offer)
    return {"site": str(board), "offerHash": sha256(offer), "referenceIds": [item["id"] for item, _ in entries]}


def node_gate(command, project, payload=None):
    cli = SKILL_ROOT / "templates/deck-starter/layout-review.js"
    result = subprocess.run(["node", str(cli), command, str(project)], text=True, capture_output=True,
                            input=json.dumps(payload, ensure_ascii=False) if payload is not None else None)
    if result.returncode:
        raise ReviewError(result.stdout.strip() or result.stderr.strip())
    return json.loads(result.stdout)


def build(spec_file, out_dir, library_file=None):
    spec_file = Path(spec_file).resolve()
    project = spec_file.parent
    selection = node_gate("references", project)
    spec, _ = read_json(spec_file)
    require(spec.get("schemaVersion") == 1, "spec schemaVersion must be 1")
    title = nonempty_string(spec.get("title"), "spec title")
    source_path = safe_path(project, spec.get("contentFile"), "contentFile path")
    source_data = source_path.read_bytes()
    source_text = source_data.decode("utf-8")
    library_path = Path(library_file).resolve() if library_file else project / read_json(project / "data/reference-offer.json")[0]["libraryFile"]
    library, library_data = read_json(library_path)
    offer, _ = read_json(project / "data/reference-offer.json")
    require(sha256(library_data) == offer.get("libraryHash"), "reference libraryHash mismatch")
    units, previews = validate_units(spec.get("units"), source_text, library, project, selection=selection)
    manifest = {"schemaVersion": 1, "title": title, "contentFile": spec["contentFile"],
                "contentHash": sha256(source_data), "libraryHash": sha256(library_data), "units": units,
                "referenceHash": selection["referenceHash"]}
    manifest["boardId"] = board_id(manifest)
    manifest_data = json_bytes(manifest)
    manifest_hash = sha256(manifest_data)
    payload = {"manifest": manifest, "manifestHash": manifest_hash, "library": library,
               "previews": {path: data.decode("utf-8") for path, data in previews.items() if path.endswith(".html")},
               "images": {path: "data:" + image_mime(Path(path), data) + ";base64," + base64.b64encode(data).decode("ascii")
                          for path, data in previews.items() if not path.endswith(".html")}}
    template = (TEMPLATE_ROOT / "index.html").read_text(encoding="utf-8")
    stylesheet = (TEMPLATE_ROOT / "board.css").read_text(encoding="utf-8")
    javascript = (TEMPLATE_ROOT / "board.js").read_text(encoding="utf-8")
    page = template.replace("/*__BOARD_CSS__*/", stylesheet).replace("/*__BOARD_JS__*/", javascript)
    page = page.replace("__BOARD_PAYLOAD__", embedded_json(payload))
    out = Path(out_dir).absolute()
    require(out.resolve().is_relative_to(project.resolve()) and out.resolve() != project.resolve(),
            "output path must be a subdirectory of the project root")
    out.mkdir(parents=True, exist_ok=True)
    files = {**previews, "library.json": library_data, "manifest.json": manifest_data, "index.html": page.encode("utf-8")}
    # Validate every destination before making any write, including pre-existing symlinks.
    destinations = {name: safe_path(out, name, "output path", must_exist=False) for name in files}
    require(len(set(destinations.values())) == len(destinations), "output path collision through symlink")
    for name, data in files.items():
        destination = destinations[name]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return {"boardId": manifest["boardId"], "manifestHash": manifest_hash, "units": len(units), "site": str(out)}


def validate_decision(decision, manifest, manifest_hash):
    require(decision.get("schemaVersion") == 1, "decision schemaVersion must be 1")
    require(decision.get("choiceSource") == "user", "decision choiceSource must be user")
    for key, expected in (("boardId", manifest["boardId"]), ("contentHash", manifest["contentHash"]),
                          ("libraryHash", manifest["libraryHash"]), ("manifestHash", manifest_hash)):
        require(decision.get(key) == expected, f"decision {key} mismatch")
    choices = decision.get("choices")
    require(isinstance(choices, dict), "decision choices must be an object")
    unit_ids = {unit["id"] for unit in manifest["units"]}
    require(set(choices) == unit_ids, "decision choices must cover every unit with no unknown ids")
    for unit in manifest["units"]:
        require(isinstance(choices[unit["id"]], str) and choices[unit["id"]] in {v["id"] for v in unit["variants"]},
                f"decision has unknown variant for {unit['id']}")
    comments = decision.get("comments")
    require(isinstance(comments, dict) and set(comments).issubset(unit_ids)
            and all(isinstance(comment, str) for comment in comments.values()), "decision comments contain unknown ids or non-string values")
    timestamp = decision.get("exportedAt")
    require(isinstance(timestamp, str) and bool(timestamp.strip()), "decision exportedAt is required")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "decision exportedAt must include timezone")
    except ValueError as exc:
        raise ReviewError("decision exportedAt must be an ISO timestamp") from exc


def check(site_dir, decision_file, project_root):
    site = Path(site_dir).resolve()
    project = Path(project_root).resolve()
    manifest, manifest_data = read_json(safe_path(site, "manifest.json", "manifest path"))
    require(manifest.get("schemaVersion") == 1, "manifest schemaVersion must be 1")
    nonempty_string(manifest.get("title"), "manifest title")
    source_path = safe_path(project, manifest.get("contentFile"), "contentFile path")
    source_data = source_path.read_bytes()
    require(manifest.get("contentHash") == sha256(source_data), "contentHash mismatch: current contentFile changed")
    library, library_data = read_json(safe_path(site, "library.json", "library path"))
    require(manifest.get("libraryHash") == sha256(library_data), "libraryHash mismatch")
    # Revalidate semantic constraints, not just byte hashes claimed by the manifest.
    meta = read_json(project / "deck.json")[0] if (project / "deck.json").exists() else {}
    selection = None
    if "referenceHash" in manifest or meta.get("layoutReview", {}).get("referenceChoice"):
        selection = node_gate("references", project)
        require(selection["referenceHash"] == manifest.get("referenceHash"), "manifest.referenceHash mismatch")
    units, _ = validate_units(manifest.get("units"), source_data.decode("utf-8"), library, site, frozen=True, selection=selection)
    require(manifest.get("boardId") == board_id(manifest), "manifest boardId does not match its content and structure")
    decision, _ = read_json(Path(decision_file).resolve())
    validate_decision(decision, manifest, sha256(manifest_data))
    return {"boardId": manifest["boardId"], "units": len(units), "choiceSource": "user", "status": "approved"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    refs = sub.add_parser("references", help="Show original reference pages before generating text layouts")
    refs.add_argument("project")
    refs.add_argument("ids", nargs="*")
    refs.add_argument("--page", action="append", default=[], metavar="TITLE=PROJECT_IMAGE")
    build_parser = sub.add_parser("build", help="Package validated, agent-prepared alternatives")
    build_parser.add_argument("spec")
    build_parser.add_argument("--out", required=True)
    build_parser.add_argument("--library")
    check_parser = sub.add_parser("check", help="Verify a complete user decision and all frozen inputs")
    check_parser.add_argument("site")
    check_parser.add_argument("--decision", required=True)
    check_parser.add_argument("--project", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "references":
            result = reference_options(args.project, args.ids, args.page)
        elif args.command == "build":
            result = build(args.spec, args.out, args.library)
        else:
            result = check(args.site, args.decision, args.project)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ReviewError, OSError, UnicodeError) as exc:
        print(f"layout-review: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
