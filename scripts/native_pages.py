"""Populate pages of trusted local originals and render the resulting Office files.

Field keys are source shape IDs. Text and omissions are the only editable inputs.
The slide, its layout/master/theme and its chart, workbook and media parts travel
together. A picture original occupies the entire page with its own aspect ratio.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
from io import BytesIO
from itertools import count
from math import cos, isclose, radians, sin
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.oxml import CT_Relationships
from pptx.opc.packuri import PackURI
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches

IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}
SHARED = {RT.SLIDE_MASTER, RT.SLIDE_LAYOUT, RT.THEME, RT.IMAGE}
EXCLUDED = {RT.NOTES_SLIDE, RT.COMMENTS}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


@lru_cache(maxsize=4)
def _load(path, mtime_ns, size):
    try:
        return Presentation(path)
    except Exception as exc:
        raise ValueError(f"Cannot read PowerPoint source {path}: {exc}") from exc


def _deck(path):
    stat = path.stat()
    return _load(path.resolve(), stat.st_mtime_ns, stat.st_size)


def _page(deck, page):
    if type(page) is not int or not 1 <= page <= len(deck.slides):
        raise ValueError(f"Page {page!r} outside 1..{len(deck.slides)}")
    return deck.slides[page - 1]


def _source(path, page):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError(f"Source file does not exist: {path}")
    if path.suffix.lower() == ".pptx":
        deck = _deck(path)
        return deck, _page(deck, page)
    if path.suffix.lower() not in IMAGE_TYPES:
        raise ValueError(f"Unsupported original {path.name}. Supply a PPTX, JPEG or PNG file.")
    if type(page) is not int or page != 1:
        raise ValueError("A picture original has only page 1")
    with Image.open(path) as image:
        if image.format != IMAGE_TYPES[path.suffix.lower()] or getattr(image, "n_frames", 1) != 1:
            raise ValueError(f"Expected a single {IMAGE_TYPES[path.suffix.lower()]} picture: {path}")
        image.verify()
        return None, image.size


def _chart_value(value, code):
    """Format the plain decimal/percentage/quoted-unit codes used by the catalog."""
    fmt = re.fullmatch(r'(?:#,##)?0(?:\.(0+))?(%|"(.*?)")?', code or "")
    if not fmt:
        return value
    number = float(value)
    if fmt[2] == "%":
        number *= 100
    return f"{number:.{len(fmt[1] or '')}f}" + (fmt[3] if fmt[3] is not None else fmt[2] or "")


def _chart_text(chart):
    """Read displayed editable labels, excluding hidden axes and workbook-only cells."""
    root = chart._chartSpace
    texts = []
    for title in root.xpath(".//c:title[not(../c:delete[@val='1'])] | .//c:dLbl[not(c:delete[@val='1'])]/c:tx"):
        for paragraph in title.xpath(".//a:p"):
            texts.append("".join(paragraph.itertext(qn("a:t"))))
        texts.extend(title.xpath(".//c:strRef/c:strCache/c:pt/c:v/text()"))
    hidden_entries = set(root.xpath(".//c:legendEntry[c:delete[@val='1']]/c:idx/@val"))
    for series in root.xpath(".//c:ser"):
        if chart.has_legend and not hidden_entries.intersection(series.xpath("./c:idx/@val")):
            texts.extend(series.xpath("./c:tx/c:v/text() | ./c:tx/c:strRef/c:strCache/c:pt/c:v/text()"))
        options = series.xpath("./c:dLbls") or series.getparent().xpath("./c:dLbls")
        if not options:
            continue
        labels = options[0]
        if labels.xpath("./c:showVal[@val='1' or @val='true']"):
            code = labels.xpath("./c:numFmt/@formatCode") or series.xpath("./c:val//c:formatCode/text()")
            excluded = set(labels.xpath("./c:dLbl[c:delete[@val='1'] or c:showVal[@val='0'] or c:tx]/c:idx/@val"))
            for point in series.xpath("./c:val//c:pt | ./c:yVal//c:pt"):
                value = point.findtext(qn("c:v"))
                if value and point.get("idx") not in excluded:
                    try:
                        texts.append(_chart_value(value, code[0] if code else None))
                    except ValueError:
                        texts.append(value)
    axes = root.xpath(".//c:catAx[not(c:delete[@val='1']) and not(c:tickLblPos[@val='none'])]")
    if axes:
        for categories in root.xpath(".//c:ser[1]/c:cat"):
            texts.extend(categories.xpath(".//c:pt/c:v/text()"))
    return texts


def _frame_text(body):
    """Keep run boundaries invisible and keep paragraph and line boundaries visible."""
    paragraphs = []
    for para in body.findall(qn("a:p")):
        words = []
        for child in para:
            if child.tag == qn("a:br"):
                words.append("\n")
            elif child.tag in {qn("a:r"), qn("a:fld")}:
                if child.xpath("./a:rPr/a:noFill | ./a:rPr/a:solidFill/*/a:alpha[@val='0']"):
                    continue
                words.append(child.findtext(qn("a:t"), ""))
        paragraphs.append("".join(words))
    return "\n".join(paragraphs)


def _strings(shape):
    if shape.has_text_frame:
        body = shape._element.find(qn("p:txBody"))
        return [_frame_text(body)] if body is not None else []
    if shape.has_table:
        return [_frame_text(cell.text_frame._txBody) for cell in shape.table.iter_cells()
                if not cell.is_spanned]
    if shape.has_chart:
        return _chart_text(shape.chart)
    return []


def _kind(shape):
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        return "group"
    if shape.has_table:
        return "table"
    if shape.has_chart:
        return "chart"
    if shape.shape_type in {MSO_SHAPE_TYPE.PICTURE, MSO_SHAPE_TYPE.LINKED_PICTURE}:
        return "picture"
    if shape.has_text_frame:
        if (shape.is_placeholder or shape._element.xpath("./p:nvSpPr/p:cNvSpPr[@txBox='1' or @txBox='true']")
                or any(t.strip() for t in shape._element.xpath("./p:txBody/a:p/*/a:t/text()"))):
            return "text"
    return "shape"


def _shape_projection(shape, parent):
    """Map a unit square to page coordinates, including group/shape rotation and flips."""
    x, y = shape.left or 0, shape.top or 0
    w, h = shape.width or 0, shape.height or 0
    center_x, center_y = x + w / 2, y + h / 2
    angle = radians(shape.rotation)
    c, s = cos(angle), sin(angle)
    transforms = shape._element.xpath("./p:spPr/a:xfrm | ./p:grpSpPr/a:xfrm | ./p:xfrm")
    if transforms:
        if transforms[0].get("flipH") in {"1", "true"}:
            w = -w
        if transforms[0].get("flipV") in {"1", "true"}:
            h = -h

    def project(u, v):
        dx, dy = (u - 0.5) * w, (v - 0.5) * h
        return parent(center_x + c * dx - s * dy, center_y + s * dx + c * dy)
    return project


def _walk(shapes, canvas, parent_visible, parent):
    for shape in shapes:
        project = _shape_projection(shape, parent)
        corners = [project(x, y) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        xs, ys = zip(*corners)
        bounds = min(xs), min(ys), max(xs), max(ys)
        l, t, r, b = bounds
        visible = (parent_visible and not shape._element.xpath("./*/p:cNvPr[@hidden='1' or @hidden='true']")
                   and r > l and b > t and l < canvas[0] and t < canvas[1] and r > 0 and b > 0)
        yield shape, visible, bounds, corners
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            transform = shape._element.grpSpPr.xfrm
            if transform is None or transform.chExt is None or transform.chOff is None:
                yield from _walk(shape.shapes, canvas, visible, parent)
            else:
                def group_point(x, y):
                    return project((x - transform.chOff.x) / (transform.chExt.cx or 1),
                                   (y - transform.chOff.y) / (transform.chExt.cy or 1))
                yield from _walk(shape.shapes, canvas, visible, group_point)


@lru_cache(maxsize=64)
def _opaque_image(part):
    try:
        with Image.open(BytesIO(part.blob)) as image:
            if "transparency" in image.info:
                return False
            if "A" in image.getbands():
                return image.getchannel("A").getextrema()[0] == 255
            return True
    except OSError:
        return False


def _opaque_rectangle(shape):
    element = shape._element
    if element.xpath("./p:spPr[a:prstGeom[@prst='rect']]/a:solidFill"
                     "[not(.//a:alpha[@val!='100000'] or .//a:alphaMod or .//a:alphaOff)]"):
        return True
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE and not element.xpath(
            "./p:spPr/a:custGeom | ./p:spPr/a:prstGeom[@prst!='rect']"):
        ids = element.xpath("./p:blipFill/a:blip[not(*)]/@r:embed")
        return bool(ids and _opaque_image(shape.part.related_part(ids[0])))
    return False


def _shapes(shapes, canvas):
    # Reverse z-order allows a fully opaque rectangle to hide a text box.
    # Limit occlusion to known opaque fills/pictures with axis-aligned bounds.
    walked = list(_walk(shapes, canvas, True, lambda x, y: (x, y)))
    front, result = [], []
    for shape, visible, (l, t, r, b), corners in reversed(walked):
        if visible and any(x <= l and y <= t and u >= r and v >= b for x, y, u, v in front):
            visible = False
        result.append((shape, visible))
        if visible and _opaque_rectangle(shape):
            if all((isclose(x, l, abs_tol=0.1) or isclose(x, r, abs_tol=0.1)) and
                   (isclose(y, t, abs_tol=0.1) or isclose(y, b, abs_tol=0.1)) for x, y in corners):
                front.append((l, t, r, b))
    return reversed(result)


def inspect_page(path, page=1):
    """List source IDs, permitted shape types, text and nominal page visibility."""
    deck, source = _source(path, page)
    if deck is None:
        return [dict(id=2, name=Path(path).name, type="picture", text="", visible=True)]
    return [dict(id=s.shape_id, name=s.name, type=_kind(s), text="\n".join(_strings(s)), visible=visible)
            for s, visible in _shapes(source.shapes, (deck.slide_width, deck.slide_height))]


def visible_text(pptx, page=1):
    """Slide-local editable strings, ignoring notes, picture alt text and non-displayed shapes."""
    deck, source = _source(pptx, page)
    if deck is None or source._element.get("show") in {"0", "false"}:
        return []
    return [text for shape, visible in _shapes(source.shapes, (deck.slide_width, deck.slide_height))
            if visible for text in _strings(shape) if text.strip()]


def _edits(fields, omit):
    if not isinstance(fields, dict) or any(not isinstance(k, str) or not re.fullmatch(r"[1-9][0-9]*", k)
                                          or not isinstance(v, str) for k, v in fields.items()):
        raise ValueError("fields must map positive decimal source shape IDs (strings) to text")
    if not isinstance(omit, list) or any(type(i) is not int or i < 1 for i in omit) or len(omit) != len(set(omit)):
        raise ValueError("omit must be a list of distinct positive integer source shape IDs")
    edits = {int(k): v for k, v in fields.items()}
    if edits.keys() & set(omit):
        raise ValueError("A shape cannot be both edited and omitted")
    return edits, set(omit)


def _main_run_properties(runs):
    # Office can split one style into many runs for spelling and language.
    # Compare visual properties, weighted by the number of characters styled.
    weights, originals = {}, {}
    for run in runs:
        if run.tag == qn("a:br"):
            continue
        properties = run.find(qn("a:rPr"))
        key = b""
        if properties is not None:
            visual = deepcopy(properties)
            for attr in ("lang", "altLang", "dirty", "err", "smtClean", "smtId", "noProof"):
                visual.attrib.pop(attr, None)
            if visual.attrib or len(visual):
                key = etree.tostring(visual, method="c14n", exclusive=True)
        originals.setdefault(key, properties)
        count = len("".join(run.findtext(qn("a:t"), "").split()))
        weights[key] = weights.get(key, 0) + count
    return originals[max(weights, key=weights.get)] if weights else None


def _replace_text(shape, text):
    # Reuse source paragraph/run properties; when adding paragraphs, inherit the last one.
    body = shape.text_frame._txBody
    original = list(body.findall(qn("a:p")))
    for p in original:
        body.remove(p)
    for i, line in enumerate(text.split("\n")):
        p = deepcopy(original[min(i, len(original) - 1)])
        runs = [r for r in p if r.tag in {qn("a:br"), qn("a:r"), qn("a:fld")}]
        old_line = "".join("\v" if r.tag == qn("a:br") else r.findtext(qn("a:t"), "") for r in runs)
        if i < len(original) and line == old_line:
            body.append(p)
            continue
        properties = _main_run_properties(runs)
        run = OxmlElement("a:r")
        if properties is not None:
            run.append(deepcopy(properties))
        for r in runs:
            p.remove(r)
        t = OxmlElement("a:t")
        t.text = line
        run.append(t)
        p.insert_element_before(run, "a:endParaRPr")
        body.append(p)


def _apply(slide, fields, omit, canvas):
    if not fields and not omit:
        return
    by_id = {}
    for shape, _, _, _ in _walk(slide.shapes, canvas, True, lambda x, y: (x, y)):
        if shape.shape_id in by_id:
            raise ValueError(f"Duplicate shape ID {shape.shape_id} in original")
        by_id[shape.shape_id] = shape
    unknown = (fields.keys() | omit) - by_id.keys()
    if unknown:
        raise ValueError(f"Unknown source shape IDs: {sorted(unknown)}")
    for shape_id in fields.keys() | omit:
        shape = by_id[shape_id]
        for parent in shape._element.iterancestors(qn("p:grpSp")):
            group_id = int(parent.xpath("./p:nvGrpSpPr/p:cNvPr/@id")[0])
            if group_id in omit:
                raise ValueError(f"Shape {shape_id} is in omitted group {group_id}")
    for shape_id, value in fields.items():
        shape = by_id[shape_id]
        if _kind(shape) != "text":
            raise ValueError(f"Shape {shape_id} is not an editable source text slot")
        text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\v", "\n")
        if shape.text.replace("\v", "\n") != text:
            _replace_text(shape, text)
    dropped = set()
    for shape_id in omit:
        element = by_id[shape_id]._element
        for child in element.iter():
            dropped.update(v for k, v in child.attrib.items() if k.startswith(REL_NS))
        element.getparent().remove(element)
    if dropped:
        retained = {v for child in slide._element.iter() for k, v in child.attrib.items() if k.startswith(REL_NS)}
        for rid in dropped - retained:
            if rid in slide.part.rels:
                slide.part.drop_rel(rid)


class _PartCopies:
    """Copy the OPC dependency graph, keeping original local relationship IDs."""
    def __init__(self, destination):
        self.dest = destination
        self.names = {p.partname for p in destination.part.package.iter_parts()}
        self.shared = {}
        ids = [int(n) for n in destination._element.xpath("./p:sldMasterIdLst/p:sldMasterId/@id")]
        for master in destination.slide_masters:
            ids.extend(int(n) for n in master._element.xpath("./p:sldLayoutIdLst/p:sldLayoutId/@id"))
        self.master_ids = count(max(ids) + 1)

    def name(self, source):
        path = PurePosixPath(source.partname)
        stem = re.sub(r"[0-9]+$", "", path.stem)
        for i in count(1):
            candidate = PackURI(str(path.with_name(f"{stem}{i}{path.suffix}")))
            if candidate not in self.names:
                self.names.add(candidate)
                return candidate

    def copy(self, source, role, local):
        cache = self.shared if role in SHARED else local
        if source in cache:
            return cache[source]
        package = self.dest.part.package
        clone = type(source).load(self.name(source), source.content_type, package, source.blob)
        cache[source] = clone
        targets = {}
        rels = CT_Relationships.new()
        for rel in source.rels.values():
            if rel.reltype in EXCLUDED:
                continue
            if rel.is_external:
                if rel.reltype != RT.HYPERLINK:
                    raise ValueError(f"Externally linked media is unsupported: {source.partname}")
                target = rel.target_ref
            else:
                if rel.reltype == RT.SLIDE:
                    raise ValueError("Internal links to other slides are unsupported; remove the link from the original")
                part = self.copy(rel.target_part, rel.reltype, local)
                targets[part.partname] = part
                target = part.partname.relative_ref(clone.partname.baseURI)
            rels.add_rel(rel.rId, rel.reltype, target, rel.is_external)
        clone.load_rels_from_xml(rels, targets)
        if role == RT.SLIDE_MASTER:
            rid = self.dest.part.relate_to(clone, RT.SLIDE_MASTER)
            self.dest._element.sldMasterIdLst._add_sldMasterId(id=next(self.master_ids), rId=rid)
            for layout in clone._element.xpath("./p:sldLayoutIdLst/p:sldLayoutId"):
                layout.set("id", str(next(self.master_ids)))
        return clone


def _table_styles(source, dest):
    """Merge custom styles by Office style GUID; fail on incompatible definitions."""
    styles = [r.target_part for r in source.part.rels.values() if r.reltype == RT.TABLE_STYLES]
    if not styles:
        return
    target = dest.part.part_related_by(RT.TABLE_STYLES)
    old, new = etree.fromstring(target.blob), etree.fromstring(styles[0].blob)
    existing = {s.get("styleId"): s for s in old}
    for style in new:
        key = style.get("styleId")
        if key in existing:
            if etree.tostring(existing[key], method="c14n", exclusive=True) != etree.tostring(style, method="c14n", exclusive=True):
                raise ValueError(f"Different table styles have the same identifier {key}")
        else:
            old.append(deepcopy(style))
    target.blob = etree.tostring(old, encoding="UTF-8", xml_declaration=True, standalone=True)


def _native_canvas(size):
    # The catalog exports from PowerPoint and Figma differ by ~300 EMUs.
    # Snap that rounding to a single canvas so selecting a subset or changing
    # source order cannot change a reviewed PDF's page size.
    canonical = (Inches(13 + 1/3), Inches(7.5))
    return canonical if all(isclose(a, b, rel_tol=0.0001) for a, b in zip(size, canonical)) else size


def build_pages(pages, output):
    """Populate and atomically save selected originals in sequence; return the PPTX path."""
    if not isinstance(pages, list) or not pages:
        raise ValueError("At least one source page is required")
    output = Path(output).resolve()
    if output.suffix.lower() != ".pptx":
        raise ValueError("PowerPoint output needs the .pptx extension")
    prepared = []
    canvas = None
    for entry in pages:
        if not isinstance(entry, dict) or set(entry) != {"path", "page", "fields", "omit", "referenceId"}:
            raise ValueError("Each page requires path, page, fields, omit and referenceId")
        if not isinstance(entry["referenceId"], str) or not entry["referenceId"].strip():
            raise ValueError("referenceId must be a nonempty string")
        path = Path(entry["path"]).resolve()
        if path == output:
            raise ValueError("Output would overwrite the source original")
        deck, source = _source(path, entry["page"])
        fields, omit = _edits(entry["fields"], entry["omit"])
        if deck is not None:
            if source._element.get("show") in {"0", "false"}:
                raise ValueError(f"{path.name} page {entry['page']} is hidden. Unhide it in the source to use it.")
            size = _native_canvas((deck.slide_width, deck.slide_height))
            if canvas is None:
                canvas = size
            if canvas != size:
                raise ValueError("PowerPoint originals have different page sizes; use matching source canvases")
        elif fields or omit:
            raise ValueError("A picture original can only be used as an unchanged whole page")
        prepared.append((path, deck, source, fields, omit))
    if canvas is None:
        w, h = prepared[0][2]
        canvas = (Inches(13 + 1/3), round(Inches(13 + 1/3) * h / w))
    dest = Presentation()
    dest.slide_width, dest.slide_height = canvas
    copies = _PartCopies(dest)
    source_decks = set()
    for path, deck, source, fields, omit in prepared:
        if deck is None:
            w, h = source
            if abs(h - w * canvas[1] / canvas[0]) > max(1.0, h * 0.001):
                raise ValueError(f"Picture aspect ratio differs from the slide canvas: {path.name}")
            slide = dest.slides.add_slide(dest.slide_layouts[6])
            slide.shapes.add_picture(str(path), 0, 0, width=canvas[0], height=canvas[1])
            copies.names.update(p.partname for p in dest.part.package.iter_parts())
            continue
        if path not in source_decks:
            _table_styles(deck, dest)
            if not source_decks:
                original = deck._element.find(qn("p:defaultTextStyle"))
                default = dest._element.find(qn("p:defaultTextStyle"))
                if original is not None and default is not None:
                    dest._element.replace(default, deepcopy(original))
            source_decks.add(path)
        part = copies.copy(source.part, RT.SLIDE, {})
        _apply(part.slide, fields, omit, canvas)
        rid = dest.part.relate_to(part, RT.SLIDE)
        dest._element.get_or_add_sldIdLst().add_sldId(rid)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp) / "assembled.pptx"
        dest.save(staged)
        os.replace(staged, output)
    return output


def _visual_digest(part, role, cache, blob=None):
    # The master -> list of available layouts is an editing menu. The current
    # page already identifies its own layout, which points back to its master.
    if part in cache:
        return cache[part]
    data = part.blob if blob is None else blob
    if role == RT.SLIDE_MASTER:
        root = etree.fromstring(data)
        for layouts in root.findall(qn("p:sldLayoutIdLst")):
            root.remove(layouts)
        data = etree.tostring(root, method="c14n")
    digest = hashlib.sha256(data)
    for rel in sorted(part.rels.values(), key=lambda r: r.rId):
        if rel.reltype in EXCLUDED or (role == RT.SLIDE_MASTER and rel.reltype == RT.SLIDE_LAYOUT):
            continue
        if rel.reltype == RT.SLIDE:
            raise ValueError("Slide-to-slide links cannot be verified independently")
        target = rel.target_ref if rel.is_external else _visual_digest(rel.target_part, rel.reltype, cache)
        digest.update(repr((rel.rId, rel.reltype, target)).encode())
    cache[part] = digest.hexdigest()
    return cache[part]


def slide_signature(path, page=1):
    """Fingerprint a selected slide and its visual dependencies independent of OPC filenames."""
    deck, source = _source(path, page)
    if deck is None:
        raise ValueError("A slide signature requires an assembled PPTX")
    blob = None
    size_key = tuple(round(v / Inches(0.01)) for v in (deck.slide_width, deck.slide_height))
    if len(source.shapes) == 1:
        shape = source.shapes[0]
        if (shape.shape_type == MSO_SHAPE_TYPE.PICTURE and
                (shape.left, shape.top, shape.width, shape.height) == (0, 0, deck.slide_width, deck.slide_height)):
            # An unchanged full-page plate can travel from a standalone review
            # to a same-aspect native canvas with different physical dimensions.
            root = deepcopy(source._element)
            extent = root.xpath("./p:cSld/p:spTree/p:pic/p:spPr/a:xfrm/a:ext")[0]
            extent.set("cx", "1")
            extent.set("cy", "1")
            blob = etree.tostring(root, method="c14n")
            size_key = (round(deck.slide_width / deck.slide_height, 3),)
    digest = hashlib.sha256(repr(size_key).encode())
    digest.update(_visual_digest(source.part, RT.SLIDE, {}, blob).encode())
    for table in source._element.xpath(".//a:tbl"):
        for rel in deck.part.rels.values():
            if rel.reltype == RT.TABLE_STYLES:
                styles = etree.fromstring(rel.target_part.blob)
                key = table.xpath(".//a:tableStyleId/text()") or [styles.get("def")]
                for style in styles:
                    if style.get("styleId") in key:
                        digest.update(etree.tostring(style, method="c14n", exclusive=True))
    return digest.hexdigest()


def _office():
    for name in ("soffice", "libreoffice"):
        if command := shutil.which(name):
            return command
    for base in (Path("/Applications"), Path.home() / "Applications"):
        command = base / "LibreOffice.app/Contents/MacOS/soffice"
        if command.is_file():
            return str(command)
    raise ValueError("Install LibreOffice and add soffice to PATH to render PowerPoint originals")


def _run(args, **kwargs):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=300, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"{Path(args[0]).name} could not run: {exc}") from exc
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} failed ({result.returncode}): {result.stdout} {result.stderr}")
    return result.stdout + result.stderr


def render_pdf(pptx, output_pdf):
    """Export a native, text/vector Office PDF to the given path."""
    pptx = Path(pptx).resolve()
    output = Path(output_pdf).resolve()
    if not pptx.is_file() or pptx.suffix.lower() != ".pptx" or output.suffix.lower() != ".pdf":
        raise ValueError("render_pdf needs a local .pptx input and .pdf output")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        profile = work / "profile"
        env = os.environ.copy()
        if sys.platform == "darwin":
            # Headless fontconfig builds can omit the standard macOS font
            # folders. Keep caller overrides, otherwise supply all local roots.
            font_dirs = [Path.home() / "Library/Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts")]
            config = etree.Element("fontconfig")
            for path in font_dirs:
                etree.SubElement(config, "dir").text = str(path)
            etree.SubElement(config, "cachedir").text = str(work / "fontcache")
            fontconfig = work / "fonts.conf"
            fontconfig.write_bytes(etree.tostring(config))
            env.setdefault("FONTCONFIG_FILE", str(fontconfig))
            env.setdefault("SAL_FONTPATH", str(font_dirs[0]))
            user_fonts = profile / "user/fonts"
            user_fonts.mkdir(parents=True)
            for font in font_dirs[0].glob("Styrene*.otf"):
                (user_fonts / font.name).symlink_to(font)
        log = _run([_office(), "-env:UserInstallation=" + profile.as_uri(), "--headless", "--convert-to",
                    "pdf:impress_pdf_Export", "--outdir", str(work), str(pptx)], env=env)
        pdf = work / (pptx.stem + ".pdf")
        if not pdf.is_file() or pdf.read_bytes()[:5] != b"%PDF-":
            raise ValueError(f"LibreOffice did not produce a PDF from {pptx.name}: {log}")
        os.replace(pdf, output)
    return output


def render_pages(pptx, output_dir):
    """Render the deck in one Office export; rasterize its PDF pages in sequence."""
    command = shutil.which("pdftoppm")
    if command is None:
        raise ValueError("Install Poppler (pdftoppm) to render PNG page previews")
    pptx = Path(pptx).resolve()
    count_pages = len(_deck(pptx).slides)
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        pdf = render_pdf(pptx, work / "pages.pdf")
        _run([command, "-png", "-scale-to", "1440", str(pdf), str(work / "page")])
        files = sorted(work.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        if len(files) != count_pages:
            raise ValueError(f"Expected {count_pages} pages, rendered {len(files)}. Check the original for hidden slides.")
        results = []
        for i, file in enumerate(files, 1):
            target = output / f"page-{i}.png"
            os.replace(file, target)
            results.append(target)
    return results
