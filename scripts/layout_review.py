#!/usr/bin/env python3
"""Offer original pages, render selected native layouts and export the approved deck."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from datetime import datetime
import hashlib
import html
import subprocess
import uuid
from contextlib import contextmanager
import fcntl
import os
import tempfile
import json
from pathlib import Path, PurePosixPath
import re
import sys
import unicodedata


SKILL_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = SKILL_ROOT / "templates/layout-choice-site"
SOURCE_FILES = {
    "templates": "reference/library-200/assets/alfa-200.pptx",
    "figma": "reference/alfa-figma-21/originals.pptx",
}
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
    require(
        isinstance(relative, str) and relative.strip(),
        f"{label}: relative path required",
    )
    path = PurePosixPath(relative)
    require(
        not path.is_absolute()
        and "\\" not in relative
        and ":" not in relative
        and not any(part in {"..", "."} for part in relative.split("/"))
        and not any(ord(c) < 32 for c in relative),
        f"{label}: unsafe path {relative!r}",
    )
    resolved_root = root.resolve()
    result = (resolved_root / relative).resolve()
    require(
        result.is_relative_to(resolved_root), f"{label}: path escapes root: {relative}"
    )
    if must_exist:
        require(result.is_file(), f"{label}: file path does not exist: {relative}")
    return result


def nonempty_string(value, label):
    require(
        isinstance(value, str) and bool(value.strip()),
        f"{label}: nonempty string required",
    )
    return value


def identifier(value, label):
    require(
        isinstance(value, str) and bool(ID_RE.fullmatch(value)), f"{label}: invalid id"
    )
    require(
        value not in {"__proto__", "constructor", "prototype"}, f"{label}: reserved id"
    )
    return value


def tokens(text):
    return Counter(
        re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold(), re.UNICODE)
    )


def contains_tokens(required_text, actual_text, label):
    expected = tokens(required_text)
    require(bool(expected), f"{label}: text must contain words or numbers")
    missing = expected - tokens(actual_text)
    require(
        not missing,
        f"{label}: missing original text tokens: {', '.join(missing.keys())}",
    )


def image_mime(path, data):
    suffix = path.suffix.lower()
    if (
        suffix == ".png"
        and len(data) >= 24
        and data.startswith(b"\x89PNG\r\n\x1a\n")
        and data[12:16] == b"IHDR"
    ):
        require(
            int.from_bytes(data[16:20], "big") > 0
            and int.from_bytes(data[20:24], "big") > 0,
            "preview image must have nonzero dimensions",
        )
        return "image/png"
    if suffix in {".jpg", ".jpeg"} and data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise ReviewError("preview image must be a PNG or JPEG actual render")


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


def board_id(manifest):
    payload = {key: value for key, value in manifest.items() if key != "boardId"}
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return "layout-" + sha256(canonical)


def embedded_json(value):
    # HTML's script parser sees closing tags even in JSON strings.
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def reference_options(project, ids, pages, native_pages=()):
    """Show original pages without reading the brief, slide spec or authored copy."""
    project = Path(project).resolve()
    library_file = "data/approved-library.json"
    local = safe_path(project, library_file, "library", must_exist=False)
    if not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(
            (SKILL_ROOT / "reference/curated-library/catalog.json").read_bytes()
        )
    library, library_bytes = read_json(local)
    sources = library_items(library)
    entries = []
    catalog = installed_sources()
    for key in ids:
        item = catalog.get(key)
        require(
            item
            and item.get("status") == "reference"
            and sources.get(key, {}).get("status") == "reference",
            f"inactive or unknown reference: {key}",
        )
        image = safe_path(SKILL_ROOT, item.get("preview"), "original preview")
        entries.append(({"id": key, "title": item["title"]}, image))
    for page in pages:
        label, _, filename = page.partition("=")
        require(
            label.strip() and filename,
            "--page requires a title and a project image: TITLE=FILE",
        )
        image = safe_path(project, filename, "source page")
        key = "page-" + sha256(filename.encode())[:12]
        entries.append(({"id": key, "title": label, "file": filename}, image))
    for raw in native_pages:
        label, sep, spec = raw.partition("=")
        filename, mark, number = spec.rpartition("#")
        require(
            label.strip() and sep and mark and number.isdigit() and int(number) > 0,
            "--pptx-page needs TITLE=PROJECT_FILE.pptx#PAGE",
        )
        src = safe_path(project, filename, "source PowerPoint")
        require(src.suffix.lower() == ".pptx", "expected a .pptx source")
        key = "page-" + sha256((filename + "#" + str(int(number))).encode())[:12]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            blank = {
                "path": src,
                "page": int(number),
                "fields": {},
                "omit": [],
                "referenceId": key,
            }
            native().build_pages([blank], folder / "original.pptx")
            png = native().render_pages(folder / "original.pptx", folder / "render")[0]
            rel = "data/reference-pages/" + key + ".png"
            image = safe_path(project, rel, "original page render", must_exist=False)
            write_atomic(image, png.read_bytes())
        entries.append(
            (
                {
                    "id": key,
                    "title": label,
                    "file": rel,
                    "nativeFile": filename,
                    "sourcePage": int(number),
                    "sourceHash": sha256(src.read_bytes()),
                },
                image,
            )
        )
    require(
        entries and len({item["id"] for item, _ in entries}) == len(entries),
        "choose distinct originals",
    )
    cards = []
    for item, image in entries:
        data = image.read_bytes()
        uri = (
            "data:"
            + image_mime(image, data)
            + ";base64,"
            + base64.b64encode(data).decode()
        )
        item["imageHash"] = sha256(data)
        key, title = html.escape(item["id"], quote=True), html.escape(item["title"])
        cards.append(
            f'<label><img alt="{title}" src="{uri}"><input type="checkbox" value="{key}"> {title} ({key})</label>'
        )
    offer_file = safe_path(
        project, "data/reference-offer.json", "reference offer", must_exist=False
    )
    board = safe_path(
        project, "out/reference-options.html", "reference board", must_exist=False
    )
    # Preserve the identity of this project on retry. A different shortlist changes its hash.
    project_id = (
        read_json(offer_file)[0]["projectId"]
        if offer_file.exists()
        else str(uuid.uuid4())
    )
    offer = json_bytes(
        {
            "schemaVersion": 1,
            "projectId": project_id,
            "libraryFile": library_file,
            "libraryHash": sha256(library_bytes),
            "options": [item for item, _ in entries],
        }
    )
    template = (TEMPLATE_ROOT / "references.html").read_text(encoding="utf-8")
    page = template.replace("__OFFER_HASH__", sha256(offer)).replace(
        "__REFERENCE_CARDS__", "".join(cards)
    )
    board.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(board, page.encode("utf-8"))
    write_atomic(offer_file, offer)
    return {
        "site": str(board),
        "offerHash": sha256(offer),
        "referenceIds": [item["id"] for item, _ in entries],
    }


def node_gate(command, project, payload=None):
    cli = SKILL_ROOT / "templates/deck-starter/layout-review.js"
    result = subprocess.run(
        ["node", str(cli), command, str(project)],
        text=True,
        capture_output=True,
        input=json.dumps(payload, ensure_ascii=False) if payload is not None else None,
    )
    if result.returncode:
        raise ReviewError(result.stdout.strip() or result.stderr.strip())
    return json.loads(result.stdout)


def validate_decision(decision, manifest, manifest_hash):
    require(decision.get("schemaVersion") == 1, "decision schemaVersion must be 1")
    require(
        decision.get("choiceSource") == "user", "decision choiceSource must be user"
    )
    for key, expected in (
        ("boardId", manifest["boardId"]),
        ("contentHash", manifest["contentHash"]),
        ("libraryHash", manifest["libraryHash"]),
        ("manifestHash", manifest_hash),
    ):
        require(decision.get(key) == expected, f"decision {key} mismatch")
    choices = decision.get("choices")
    require(isinstance(choices, dict), "decision choices must be an object")
    unit_ids = {unit["id"] for unit in manifest["units"]}
    require(
        set(choices) == unit_ids,
        "decision choices must cover every unit with no unknown ids",
    )
    for unit in manifest["units"]:
        require(
            isinstance(choices[unit["id"]], str)
            and choices[unit["id"]] in {v["id"] for v in unit["variants"]},
            f"decision has unknown variant for {unit['id']}",
        )
    comments = decision.get("comments")
    require(
        isinstance(comments, dict)
        and set(comments).issubset(unit_ids)
        and all(isinstance(comment, str) for comment in comments.values()),
        "decision comments contain unknown ids or non-string values",
    )
    timestamp = decision.get("exportedAt")
    require(
        isinstance(timestamp, str) and bool(timestamp.strip()),
        "decision exportedAt is required",
    )
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "decision exportedAt must include timezone")
    except ValueError as exc:
        raise ReviewError("decision exportedAt must be an ISO timestamp") from exc


def native():
    # The skill runs with python -I. Load only the module beside this script.
    import importlib.util

    if "pitch_native_pages" not in sys.modules:
        location = Path(__file__).with_name("native_pages.py")
        spec = importlib.util.spec_from_file_location("pitch_native_pages", location)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules["pitch_native_pages"]


def installed_sources():
    return library_items(
        read_json(SKILL_ROOT / "reference/curated-library/catalog.json")[0]
    )


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def project_lock(project):
    project.mkdir(parents=True, exist_ok=True)
    with safe_path(
        project, ".layout-review.lock", "project lock", must_exist=False
    ).open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def selected_sources(project):
    decision = node_gate("references", project)
    offer, _ = read_json(
        safe_path(project, "data/reference-offer.json", "reference offer")
    )
    options = {o["id"]: o for o in offer["options"]}
    catalog = installed_sources()
    project_library = safe_path(
        project, offer["libraryFile"], "project reference library"
    )
    library, raw_library = read_json(project_library)
    require(sha256(raw_library) == offer["libraryHash"], "reference library changed")
    snapshot = library_items(library)
    resolved = {}
    file_hashes = {}
    for key in decision["referenceIds"]:
        identifier(key, "selected reference")
        option = options[key]
        if "file" in option:
            origin = safe_path(project, option["file"], "provided original")
            src = safe_path(
                project, option.get("nativeFile", option["file"]), "provided source"
            )
            page = option.get("sourcePage", 1)
            require(type(page) is int and page > 0, "invalid source page")
            identity = (
                option["file"]
                if "nativeFile" not in option
                else option["nativeFile"] + "#" + str(page)
            )
            require(
                key == "page-" + sha256(identity.encode())[:12],
                "provided page ID does not match the offered file",
            )
            if "nativeFile" in option:
                require(
                    src.suffix.lower() == ".pptx"
                    and sha256(src.read_bytes()) == option.get("sourceHash"),
                    "provided PowerPoint has changed; offer its original again",
                )
            kind = "provided"
        else:
            item = catalog.get(key)
            require(
                item
                and item.get("status") == "reference"
                and snapshot.get(key, {}).get("status") == "reference",
                f"inactive or unknown selected source: {key}",
            )
            src = SKILL_ROOT / SOURCE_FILES[item["collection"]]
            origin = safe_path(SKILL_ROOT, item["preview"], "catalog original")
            page = int(item["sourcePage"])
            kind = "library" if item["collection"] == "templates" else "figma"
            require(
                option["title"] == item["title"],
                f"{key}: title differs from installed catalog",
            )
        require(
            sha256(origin.read_bytes()) == option["imageHash"],
            f"{key}: original preview changed",
        )
        if src not in file_hashes:
            file_hashes[src] = sha256(src.read_bytes())
        resolved[key] = dict(
            path=src,
            original=origin,
            page=page,
            key=key,
            label=option["title"],
            kind=kind,
            sourceHash=file_hashes[src],
        )
    return decision, resolved, raw_library


def inspect_selected(project, key):
    _, sources, _ = selected_sources(project)
    require(key in sources, "inspect requires a selected reference ID")
    src = sources[key]
    return {
        "referenceId": key,
        "title": src["label"],
        "sourcePage": src["page"],
        "shapes": native().inspect_page(src["path"], src["page"]),
    }


def page_plan(src, fields, omit):
    require(
        isinstance(fields, dict)
        and all(
            k.isascii() and k.isdigit() and str(int(k)) == k and isinstance(v, str)
            for k, v in fields.items()
        ),
        "fields must map source shape IDs to text",
    )
    require(
        isinstance(omit, list)
        and all(type(i) is int and i > 0 for i in omit)
        and len(omit) == len(set(omit)),
        "omit must be a list of distinct source shape IDs",
    )
    return {
        "path": src["path"],
        "page": src["page"],
        "referenceId": src["key"],
        "fields": fields,
        "omit": omit,
    }


def compile_units(spec, sources, source_text):
    units, plans, copy = [], [], []
    seen = set()
    require(
        isinstance(spec.get("units"), list) and spec["units"],
        "at least one slide is required",
    )
    for item in spec["units"]:
        require(isinstance(item, dict), "unit must be an object")
        uid = identifier(item.get("id"), "unit id")
        require(uid not in seen, f"duplicate unit: {uid}")
        seen.add(uid)
        title = nonempty_string(item.get("title"), f"{uid}: title")
        unchanged = item.get("originalOnly", False)
        require(type(unchanged) is bool, "originalOnly must be true or false")
        text = item.get("text", "")
        require(isinstance(text, str), f"{uid}: text must be a string")
        if unchanged:
            require(
                not text.strip(),
                f"{uid}: an unchanged original has no replacement copy",
            )
        else:
            nonempty_string(text, f"{uid}: text")
            contains_tokens(title, source_text, f"{uid} title")
            contains_tokens(text, source_text, f"{uid} content")
            copy.extend([(uid + " title", title), (uid, text)])
        options = item.get("variants")
        require(
            isinstance(options, list) and options,
            f"{uid}: offer at least one compatible selected page",
        )
        variants = []
        offered = set()
        for v in options:
            require(
                isinstance(v, dict)
                and set(v) <= {"referenceId", "fields", "omit", "omitUnmappedText"},
                f"{uid}: use a selected referenceId and its native fields/omit; authored previews or layouts are unsupported",
            )
            key = identifier(v.get("referenceId"), f"{uid} referenceId")
            require(
                key in sources and key not in offered,
                f"{uid}: unselected or repeated source: {key}",
            )
            offered.add(key)
            src = sources[key]
            fields, omit = v.get("fields", {}), v.get("omit", [])
            require(
                src["path"].suffix.lower() == ".pptx" or unchanged,
                f"{key}: supply the editable PowerPoint page for new copy, or keep the selected image unchanged",
            )
            require(
                not unchanged or (not fields and not omit),
                f"{uid}: originalOnly must retain the complete original",
            )
            plan = page_plan(src, fields, omit)
            clear = v.get("omitUnmappedText", False)
            require(
                type(clear) is bool and not (clear and unchanged),
                "invalid omitUnmappedText",
            )
            if clear:
                slots = native().inspect_page(src["path"], src["page"])
                omit = sorted(
                    set(omit)
                    | {
                        s["id"]
                        for s in slots
                        if s["type"] == "text"
                        and s["text"]
                        and str(s["id"]) not in fields
                    }
                )
                plan["omit"] = omit
            plans.append(plan)
            img = src["original"]
            variants.append(
                {
                    "id": key,
                    "label": src["label"],
                    "kind": src["kind"],
                    "sourceIds": [key],
                    "sourcePage": src["page"],
                    "sourceHash": src["sourceHash"],
                    "fields": fields,
                    "omit": omit,
                    "originalImage": f"originals/{key}{img.suffix.lower()}",
                    "originalHash": sha256(img.read_bytes()),
                    "pageIndex": len(plans),
                    "previewImage": f"previews/{uid}/{key}.png",
                }
            )
        units.append(
            dict(
                id=uid,
                title=title,
                text=text,
                originalOnly=unchanged,
                variants=variants,
            )
        )
    return units, plans, copy


def validate_page_text(unit, path, index, blocks):
    if unit["originalOnly"]:
        return
    strings = native().visible_text(path, index)
    actual = " ".join(strings)
    expected = unit["text"]
    if tokens(unit["title"]) - tokens(expected):
        expected = unit["title"] + "\n" + expected
    expected_title = " ".join(unit["title"].split())
    require(
        any(expected_title in " ".join(s.split()) for s in strings),
        f"{unit['id']}: title missing from native page",
    )
    require(
        tokens(expected) == tokens(actual),
        f"{unit['id']}: native page text differs from source copy; replace or omit the original text fields",
    )
    blocks.extend((unit["id"], text) for text in strings)


def packaged_page(manifest, library, images):
    manifest_data = json_bytes(manifest)
    payload = {
        "manifest": manifest,
        "manifestHash": sha256(manifest_data),
        "library": library,
        "previews": {},
        "images": {
            name: "data:"
            + image_mime(Path(name), data)
            + ";base64,"
            + base64.b64encode(data).decode("ascii")
            for name, data in sorted(images.items())
        },
    }
    page = (TEMPLATE_ROOT / "index.html").read_text(encoding="utf-8")
    page = page.replace(
        "/*__BOARD_CSS__*/", (TEMPLATE_ROOT / "board.css").read_text(encoding="utf-8")
    )
    page = page.replace(
        "/*__BOARD_JS__*/", (TEMPLATE_ROOT / "board.js").read_text(encoding="utf-8")
    )
    return page.replace("__BOARD_PAYLOAD__", embedded_json(payload)).encode("utf-8")


def build(spec_file, out_dir, library_file=None):
    spec_file = Path(spec_file).resolve()
    project = spec_file.parent
    out = Path(out_dir).resolve()
    require(
        out.is_relative_to(project) and out != project,
        "output path must be a project subdirectory",
    )
    with project_lock(project), tempfile.TemporaryDirectory() as work:
        selection, sources, library_data = selected_sources(project)
        if library_file:
            require(
                Path(library_file).read_bytes() == library_data,
                "library differs from the selected snapshot",
            )
        spec, _ = read_json(spec_file)
        require(
            spec.get("schemaVersion") == 2,
            "Use schemaVersion 2 and selected native referenceId/fields. Rebuild authored v1 options.",
        )
        title = nonempty_string(spec.get("title"), "deck title")
        src_path = safe_path(project, spec.get("contentFile"), "content file")
        source = src_path.read_bytes()
        units, plans, blocks = compile_units(spec, sources, source.decode("utf-8"))
        folder = Path(work)
        pptx = folder / "options.pptx"
        native().build_pages(plans, pptx)
        for u in units:
            for v in u["variants"]:
                validate_page_text(u, pptx, v["pageIndex"], blocks)
        node_gate("copy", project, blocks)
        renders = native().render_pages(pptx, folder / "render")
        require(len(renders) == len(plans), "native preview page count mismatch")
        images = {}
        for u in units:
            for v in u["variants"]:
                index = v["pageIndex"]
                png = Path(renders[index - 1]).read_bytes()
                images[v["previewImage"]] = png
                images[v["originalImage"]] = sources[v["id"]]["original"].read_bytes()
                v.update(
                    previewImageHash=sha256(png),
                    nativeSignature=native().slide_signature(pptx, index),
                )
        manifest = dict(
            schemaVersion=2,
            title=title,
            contentFile=spec["contentFile"],
            contentHash=sha256(source),
            libraryHash=sha256(library_data),
            referenceHash=selection["referenceHash"],
            units=units,
        )
        manifest["boardId"] = board_id(manifest)
        files = {
            **images,
            "library.json": library_data,
            "manifest.json": json_bytes(manifest),
            "index.html": packaged_page(manifest, json.loads(library_data), images),
        }
        targets = {
            name: safe_path(out, name, "output path", must_exist=False)
            for name in files
        }
        require(len(set(targets.values())) == len(targets), "output symlink collision")
        for name, data in files.items():
            write_atomic(targets[name], data)
        return dict(
            boardId=manifest["boardId"],
            manifestHash=sha256(files["manifest.json"]),
            units=len(units),
            site=str(out),
        )


def verify_inputs(project, site, decision_file):
    manifest, raw = read_json(safe_path(site, "manifest.json", "manifest"))
    require(
        manifest.get("schemaVersion") == 2,
        "Old or unknown board: rebuild from the selected native pages",
    )
    require(manifest.get("boardId") == board_id(manifest), "manifest boardId mismatch")
    decision, receipt = read_json(decision_file)
    selection, sources, library = selected_sources(project)
    require(
        manifest.get("referenceHash") == selection["referenceHash"],
        "reference choice changed",
    )
    require(
        safe_path(site, "library.json", "frozen library").read_bytes() == library
        and manifest.get("libraryHash") == sha256(library),
        "library hash mismatch",
    )
    src = safe_path(project, manifest.get("contentFile"), "content file").read_bytes()
    require(manifest.get("contentHash") == sha256(src), "contentHash mismatch")
    units = manifest.get("units")
    require(
        isinstance(units, list)
        and units
        and all(
            isinstance(u, dict)
            and isinstance(u.get("variants"), list)
            and u["variants"]
            and all(isinstance(v, dict) for v in u["variants"])
            for u in units
        ),
        "invalid native units",
    )
    validate_decision(decision, manifest, sha256(raw))
    source_spec = {
        "units": [
            dict(
                id=u["id"],
                title=u["title"],
                text=u["text"],
                originalOnly=u["originalOnly"],
                variants=[
                    dict(referenceId=v["id"], fields=v["fields"], omit=v["omit"])
                    for v in u["variants"]
                ],
            )
            for u in units
        ]
    }
    expected, plans, copy = compile_units(source_spec, sources, src.decode("utf-8"))
    picked = []
    images = {}
    for u, e in zip(units, expected):
        for v, base in zip(u["variants"], e["variants"]):
            require(
                all(v.get(k) == val for k, val in base.items()),
                "variant does not match selected source page",
            )
            require(
                isinstance(v.get("nativeSignature"), str)
                and HASH_RE.fullmatch(v["nativeSignature"]),
                "native page signature missing",
            )
            for name, checksum in (
                ("originalImage", "originalHash"),
                ("previewImage", "previewImageHash"),
            ):
                data = safe_path(site, v[name], name).read_bytes()
                require(sha256(data) == v[checksum], name + " hash mismatch")
                images[v[name]] = data
            if decision["choices"][u["id"]] == v["id"]:
                picked.append((u, v, plans[v["pageIndex"] - 1]))
    site_html = safe_path(site, "index.html", "choice board").read_bytes()
    require(
        site_html == packaged_page(manifest, json.loads(library), images),
        "choice board differs from the native options; rebuild it",
    )
    return manifest, sha256(raw), sha256(receipt), picked, copy


def same_render(actual_path, reference_path):
    from PIL import Image, ImageChops

    with Image.open(actual_path) as actual, Image.open(reference_path) as reference:
        return (
            actual.size == reference.size
            and ImageChops.difference(
                actual.convert("RGB"), reference.convert("RGB")
            ).getbbox()
            is None
        )


def verified_pptx(project, site, decision, output):
    m, mhash, dhash, picked, copy = verify_inputs(project, site, decision)
    native().build_pages([plan for _, _, plan in picked], output)
    for i, (unit, variant, _) in enumerate(picked, 1):
        require(
            native().slide_signature(output, i) == variant["nativeSignature"],
            "final geometry or content differs from selected native page",
        )
        validate_page_text(unit, output, i, copy)
    node_gate("copy", project, copy)
    renders = native().render_pages(output, output.parent / "approved-render")
    require(len(renders) == len(picked), "unexpected final render count")
    for rendered, (_, variant, _) in zip(renders, picked):
        require(
            same_render(rendered, site / variant["previewImage"]),
            "preview differs from the rendered selected source; rebuild the board in this environment",
        )
    return (
        dict(
            status="approved",
            required=True,
            phase="final",
            boardId=m["boardId"],
            manifestHash=mhash,
            decisionHash=dhash,
            units=len(picked),
        ),
        m,
        picked,
    )


def publication_files(project, site, m, picked, pptx):
    metadata, sections = [], []
    for i, (u, v, _) in enumerate(picked, 1):
        png = safe_path(site, v["previewImage"], "chosen render").read_bytes()
        uri = "data:image/png;base64," + base64.b64encode(png).decode()
        strings = native().visible_text(pptx, i)
        # Keep the native render on screen and surface its slide-local text to
        # assistive technology and the standard per-slide numeric fact checker.
        text_elements = "".join(
            f'<div class="t"><p>{html.escape(value)}</p></div>' for value in strings
        )
        alt = "" if strings else html.escape(u["title"], quote=True)
        sections.append(
            f'<section class="slide" id="s{i}"><img alt="{alt}" src="{uri}">'
            f'<div class="transcript">{text_elements}</div></section>'
        )
        metadata.append(
            dict(
                n=i,
                title=u["title"],
                hidden=False,
                lib=[v["id"]],
                archetype="native-reference",
                layoutChoice=dict(unitId=u["id"], variantId=v["id"]),
                texts=[{"runs": [s]} for s in strings],
            )
        )
    markup = (
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="layout-review-status" content="approved"><meta name="layout-review-format" content="native">'
        "<title>"
        + html.escape(m["title"])
        + "</title><style>*{margin:0}img{display:block;width:100%;height:auto}"
        ".transcript{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}"
        ".transcript .t{width:max-content}section{break-after:page}section:last-child{break-after:auto}@page{margin:0}</style></head><body>"
        + "".join(sections)
        + "</body></html>"
    ).encode()
    files = {"out/deck.html": markup, "out/slides.json": json_bytes(metadata)}
    facts = safe_path(project, "data/facts.json", "source facts", must_exist=False)
    files["out/facts.json"] = facts.read_bytes() if facts.exists() else b"[]\n"
    return files


def check(site_dir, decision_file, project_root, exported=False):
    project, site, decision = (
        Path(project_root).resolve(),
        Path(site_dir).resolve(),
        Path(decision_file).resolve(),
    )
    with project_lock(project), tempfile.TemporaryDirectory() as work:
        checked = Path(work) / "checked.pptx"
        result, m, picked = verified_pptx(project, site, decision, checked)
        if exported:
            marker, _ = read_json(
                safe_path(project, "out/native-export.json", "completed native export")
            )
            require(
                all(
                    marker.get(k) == result[k]
                    for k in ("boardId", "manifestHash", "decisionHash")
                ),
                "final export predates the current decision",
            )
            artifact = Path(nonempty_string(marker.get("output"), "export output"))
            require(
                artifact.is_file()
                and sha256(artifact.read_bytes()) == marker.get("sha256"),
                "final export missing or changed",
            )
            files = publication_files(project, site, m, picked, checked)
            if marker.get("lightView"):
                files["out-light/deck.html"] = files["out/deck.html"]
            for name, data in files.items():
                require(
                    safe_path(project, name, "published metadata").read_bytes() == data,
                    f"published {name} has changed",
                )
            if artifact.suffix.lower() == ".pptx":
                from pptx import Presentation

                require(
                    len(Presentation(artifact).slides) == len(picked)
                    and all(
                        native().slide_signature(artifact, i) == v["nativeSignature"]
                        for i, (_, v, _) in enumerate(picked, 1)
                    ),
                    "published native slide differs from approved source",
                )
            elif artifact.suffix.lower() == ".html":
                require(
                    artifact.read_bytes() == files["out/deck.html"],
                    "published HTML differs from the selected pages",
                )
            elif artifact.suffix.lower() == ".pdf":
                prefix = Path(work) / "pdf-page"
                subprocess.run(
                    [
                        "pdftoppm",
                        "-scale-to",
                        "1440",
                        "-png",
                        str(artifact),
                        str(prefix),
                    ],
                    check=True,
                    capture_output=True,
                )
                rasters = sorted(
                    prefix.parent.glob("pdf-page-*.png"),
                    key=lambda f: int(f.stem.split("-")[-1]),
                )
                require(
                    len(rasters) == len(picked), "published PDF page count mismatch"
                )
                for path, (_, v, _) in zip(rasters, picked):
                    require(
                        same_render(path, site / v["previewImage"]),
                        "published PDF differs from the selected page",
                    )
            else:
                raise ReviewError("unrecognized export format")
        return result


def export(
    site_dir,
    decision_file,
    project_root,
    destination,
    no_overwrite=False,
    *,
    save_decision_to=None,
):
    project, site, decision = (
        Path(project_root).resolve(),
        Path(site_dir).resolve(),
        Path(decision_file).resolve(),
    )
    out = Path(destination).absolute()
    suffix = out.suffix.lower()
    require(
        suffix in {".pptx", ".pdf", ".html"}, "Choose a .pptx, .pdf or .html output"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with project_lock(project), tempfile.TemporaryDirectory(dir=out.parent) as work:
        folder = Path(work)
        pptx = folder / "deck.pptx"
        result, m, picked = verified_pptx(project, site, decision, pptx)
        require(
            not out.is_symlink()
            and not out.resolve().is_relative_to(site)
            and out.resolve() not in {p["path"].resolve() for _, _, p in picked},
            "output overlaps review inputs",
        )
        files = publication_files(project, site, m, picked, pptx)
        markup = files["out/deck.html"]
        final = pptx
        if suffix == ".pdf":
            final = folder / "deck.pdf"
            native().render_pdf(pptx, final)
        elif suffix == ".html":
            final = folder / "deck.html"
            final.write_bytes(markup)
        result.update(
            lightView=os.environ.get("THEME") == "light",
            output=str(out.resolve()),
            sha256=sha256(final.read_bytes()),
        )
        if os.environ.get("THEME") == "light":
            files["out-light/deck.html"] = markup
        targets = {
            name: safe_path(project, name, "export metadata", must_exist=False)
            for name in files
        }
        saved_receipt = None
        if save_decision_to is not None:
            relative = Path(save_decision_to).resolve().relative_to(project)
            saved_receipt = safe_path(
                project, str(relative), "saved decision", must_exist=False
            )
        if no_overwrite:
            os.link(final, out)
        else:
            os.replace(final, out)
        for name, data in files.items():
            write_atomic(targets[name], data)
        if saved_receipt:
            write_atomic(saved_receipt, decision.read_bytes())
        write_atomic(
            safe_path(
                project,
                "out/native-export.json",
                "native export receipt",
                must_exist=False,
            ),
            json_bytes(result),
        )
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    refs = sub.add_parser("references", help="Offer actual original pages before copy")
    refs.add_argument("project")
    refs.add_argument("ids", nargs="*")
    refs.add_argument(
        "--page", action="append", default=[], metavar="TITLE=PROJECT_IMAGE"
    )
    refs.add_argument(
        "--pptx-page", action="append", default=[], metavar="TITLE=PROJECT_PPTX#PAGE"
    )
    insp = sub.add_parser(
        "inspect", help="List the actual text slots of a selected source page"
    )
    insp.add_argument("project")
    insp.add_argument("reference")
    board = sub.add_parser(
        "build", help="Render a board directly from selected original pages"
    )
    board.add_argument("spec")
    board.add_argument("--out", required=True)
    board.add_argument("--library")
    live = sub.add_parser(
        "serve",
        help="Review originals and download the selected PowerPoint in one local tab",
    )
    live.add_argument("project")
    live.add_argument("--port", type=int, default=0)
    live.add_argument("--out")
    live.add_argument("--url-file")
    for cmd in ("check", "export"):
        p = sub.add_parser(cmd)
        p.add_argument("site")
        p.add_argument("--project", required=True)
        p.add_argument("--decision", required=True)
        if cmd == "export":
            p.add_argument("--out", required=True)
            p.add_argument("--no-overwrite", action="store_true")
        else:
            p.add_argument("--exported", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "references":
            project = Path(args.project).resolve()
            with project_lock(project):
                result = reference_options(project, args.ids, args.page, args.pptx_page)
            migrate = node_gate("migrate", project)
            if migrate.get("status") in {"custom", "migrated"}:
                result["starter"] = migrate
        elif args.command == "inspect":
            result = inspect_selected(Path(args.project).resolve(), args.reference)
        elif args.command == "build":
            result = build(args.spec, args.out, args.library)
            migrate = node_gate("migrate", Path(args.spec).resolve().parent)
            if migrate.get("status") in {"custom", "migrated"}:
                result["starter"] = migrate
        elif args.command == "serve":
            import importlib.util

            spec = importlib.util.spec_from_file_location(
                "layout_review_server", SKILL_ROOT / "scripts/layout_review_server.py"
            )
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)
            server.serve(
                sys.modules[__name__],
                Path(args.project).resolve(),
                args.port,
                args.out,
                args.url_file,
            )
            return 0
        elif args.command == "check":
            result = check(args.site, args.decision, args.project, args.exported)
        else:
            result = export(
                args.site, args.decision, args.project, args.out, args.no_overwrite
            )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (
        ValueError,
        KeyError,
        OSError,
        UnicodeError,
        subprocess.SubprocessError,
        ImportError,
    ) as exc:
        print(f"layout-review: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
