"""Office document text extraction shared by the read and web_fetch tools.

The parsers are optional dependencies, so they are imported lazily (docx) or
supplied by the caller (openpyxl's ``load_workbook``). Word and PowerPoint
files can also be read with the standard library alone, for installs without
python-docx / python-pptx (which need lxml), such as the mobile apps.
"""

import posixpath
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from xml.etree import ElementTree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_DGM = "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"
# Word saves a second copy of a text box for older versions in mc:Fallback. The other two are
# tracked deletions and the old place of moved text.
_SYMEX = "{http://schemas.microsoft.com/office/word/2015/wordml/symex}symEx"
_DOCX_SKIPPED = (f"{_MC}Fallback", f"{_W}del", f"{_W}moveFrom")
_NOTES_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"


def _open_package(file_path):
    try:
        return zipfile.ZipFile(file_path)
    except zipfile.BadZipFile:
        raise ValueError("Not a .docx/.pptx file. The older .doc/.ppt formats cannot be read; "
                         "save it as .docx/.pptx first.") from None


def docx_text_plain(file_path):
    """Paragraphs and table rows of a .docx in body order, then its footnotes and endnotes.

    Tracked deletions and moved-away text are left out.
    """
    return "\n".join(_plain_docx_body(file_path))


def _plain_docx_body(file_path):
    with _open_package(file_path) as archive:
        body = ElementTree.fromstring(archive.read("word/document.xml")).find(f"{_W}body")
    if body is None:
        return []
    notes = _number_docx_notes(body, file_path)
    return list(_plain_docx_blocks(body)) + notes


def _number_docx_notes(body, file_path):
    """Write a ``[^1]`` mark at each footnote and endnote reference in *body*, and return the notes as lines.

    Works on ElementTree and lxml elements. Endnotes are ``[^e1]``, as both kinds start at 1.
    """
    texts = {}
    with _open_package(file_path) as archive:
        for kind in ("footnote", "endnote"):
            if f"word/{kind}s.xml" in archive.namelist():
                for note in ElementTree.fromstring(archive.read(f"word/{kind}s.xml")).iter(f"{_W}{kind}"):
                    text = "\n".join(_plain_docx_blocks(note)).strip()
                    if text:
                        texts[f"{_W}{kind}Reference", note.get(f"{_W}id")] = text

    lines = []
    counts = {}
    for run, reference in list(_docx_note_references(body)) if texts else ():
        text = texts.get((reference.tag, reference.get(f"{_W}id")))
        if text is None:
            continue
        counts[reference.tag] = counts.get(reference.tag, 0) + 1
        prefix = "e" if reference.tag == f"{_W}endnoteReference" else ""
        mark = reference.makeelement(f"{_W}t", {})
        mark.text = f"[^{prefix}{counts[reference.tag]}]"
        run.insert(list(run).index(reference), mark)
        run.remove(reference)
        lines.append(f"{mark.text}: {text}")
    return lines


def _mc_chosen(alternate):
    """The first mc:Choice branch of an mc:AlternateContent, or mc:Fallback if none exists."""
    choice = alternate.find(f"{_MC}Choice")
    fallback = alternate.find(f"{_MC}Fallback")
    if choice is None:
        return fallback
    # Word saves some emoji as w16se:symEx, with the readable character only in the Fallback.
    if fallback is not None and any(choice.find(path) is not None for path in (_SYMEX, f"{_W}r/{_SYMEX}")):
        return fallback
    return choice


def _docx_note_references(node):
    """(run, reference) for each note that the current text of *node* refers to, in order."""
    for child in node:
        if child.tag in (f"{_W}footnoteReference", f"{_W}endnoteReference"):
            yield node, child
        elif child.tag == f"{_MC}AlternateContent":
            chosen = _mc_chosen(child)
            if chosen is not None:
                yield from _docx_note_references(chosen)
        elif child.tag not in _DOCX_SKIPPED:
            yield from _docx_note_references(child)


def _plain_docx_blocks(container):
    for element in container:
        if element.tag == f"{_W}p":
            yield _plain_docx_paragraph(element)
            for box in _docx_text_boxes(element):
                yield from _plain_docx_blocks(box)
        elif element.tag == f"{_W}sdt":
            content = element.find(f"{_W}sdtContent")
            if content is not None:
                yield from _plain_docx_blocks(content)
        elif element.tag == f"{_W}tbl":
            yield from _docx_table_rows(element, _plain_docx_blocks)


def _grid_count(node):
    try:
        return int(node.get(f"{_W}val", "0")) if node is not None else 0
    except ValueError:
        return 0


def _docx_table_rows(table, cell_blocks):
    """Read physical cells row by row. Word can omit cells at either edge."""
    columns = len(table.findall(f"{_W}tblGrid/{_W}gridCol"))
    for row in _docx_children(table, f"{_W}tr"):
        values = []
        for cell in _docx_children(row, f"{_W}tc"):
            merge = cell.find(f"{_W}tcPr/{_W}vMerge")
            if merge is not None and merge.get(f"{_W}val", "continue") == "continue":
                values.append("")
            else:
                values.append("\n".join(cell_blocks(cell)))
            span = _grid_count(cell.find(f"{_W}tcPr/{_W}gridSpan"))
            if 1 < span <= columns - len(values) + 1:
                values.extend([""] * (span - 1))

        # Omitted slots have no w:tc. Never expand a count beyond the declared grid.
        before = _grid_count(row.find(f"{_W}trPr/{_W}gridBefore"))
        after = _grid_count(row.find(f"{_W}trPr/{_W}gridAfter"))
        if 0 < before <= columns - len(values):
            values[:0] = [""] * before
        if 0 < after <= columns - len(values):
            values.extend([""] * after)
        yield "\t".join(values)


def _docx_children(container, tag):
    """The rows of a table or cells of a row, including those wrapped in a content control."""
    for child in container:
        if child.tag == tag:
            yield child
        elif child.tag == f"{_W}sdt":
            content = child.find(f"{_W}sdtContent")
            if content is not None:
                yield from _docx_children(content, tag)


def _docx_text_boxes(node):
    """The w:txbxContent of each text box anchored in *node*, for both the ElementTree and lxml readers."""
    for child in node:
        if child.tag == f"{_W}txbxContent":
            yield child
        elif child.tag == f"{_MC}AlternateContent":
            chosen = _mc_chosen(child)
            if chosen is not None:
                yield from _docx_text_boxes(chosen)
        elif child.tag not in _DOCX_SKIPPED:
            yield from _docx_text_boxes(child)


def _docx_run_nodes(container):
    """Direct content nodes of a Word run, unwrapping inline mc:AlternateContent to its chosen branch."""
    for node in container:
        if node.tag == f"{_MC}AlternateContent":
            chosen = _mc_chosen(node)
            if chosen is not None:
                yield from _docx_run_nodes(chosen)
        else:
            yield node


def _plain_docx_paragraph(paragraph):
    parts = []
    # Deleted runs can still contain ordinary tabs, breaks and nonbreaking hyphens.
    # Text boxes are read on their own, after the paragraph that anchors them.
    skipped = {run for tag in (f"{_W}del", f"{_W}moveFrom", f"{_W}txbxContent")
               for source in paragraph.iter(tag) for run in source.iter(f"{_W}r")}
    # Unchosen mc:AlternateContent branches repeat the same content for older Word versions.
    for alternate in paragraph.iter(f"{_MC}AlternateContent"):
        chosen = _mc_chosen(alternate)
        for branch in alternate:
            if branch is not chosen:
                skipped.update(branch.iter(f"{_W}r"))
    # Only what runs hold: a paragraph's own properties list tab stops as w:tab too.
    for run in paragraph.iter(f"{_W}r"):
        if run in skipped:
            continue
        for node in _docx_run_nodes(run):
            if node.tag == f"{_W}t":
                parts.append(node.text or "")
            elif node.tag == f"{_W}noBreakHyphen":
                parts.append("-")
            elif node.tag == f"{_W}tab":
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
    return "".join(parts)


def pptx_slides_plain(file_path):
    """Lines of text per slide of a .pptx, each with its speaker notes, in the presentation's slide order."""
    with _open_package(file_path) as archive:
        presentation = ElementTree.fromstring(archive.read("ppt/presentation.xml"))
        rels = ElementTree.fromstring(archive.read("ppt/_rels/presentation.xml.rels"))
        targets = {rel.get("Id"): rel.get("Target", "") for rel in rels.iter(f"{_REL}Relationship")}
        names = set(archive.namelist())
        slides = []
        for slide_id in presentation.iter(f"{_P}sldId"):
            target = targets.get(slide_id.get(f"{_R}id"), "")
            path = posixpath.normpath(posixpath.join("ppt", target)) if not target.startswith("/") else target[1:]
            if path in names:
                slide = ElementTree.fromstring(archive.read(path))
                _unwrap_alternate_content(slide)
                _add_diagram_text(slide, lambda rel_id, path=path: _read_related(archive, path, rel_id))
                notes = _speaker_notes(lambda path=path: _read_related(archive, path, _NOTES_SLIDE, "Type"))
                slides.append(list(_plain_pptx_shapes(slide)) + notes)
    return slides


def _read_related(archive, path, value, attribute="Id"):
    """The bytes of the part that the part at *path* refers to by this relationship id, or another attribute."""
    folder, name = posixpath.split(path)
    for rel in ElementTree.fromstring(archive.read(f"{folder}/_rels/{name}.rels")).iter(f"{_REL}Relationship"):
        if rel.get(attribute) == value:
            return archive.read(posixpath.normpath(posixpath.join("/", folder, rel.get("Target", "")))[1:])
    raise KeyError(value)


def _speaker_notes(read_notes):
    """A heading and the lines of a slide's speaker notes, which are saved in a part of their own, if it has any."""
    try:
        page = ElementTree.fromstring(read_notes())
    except (KeyError, ValueError, ElementTree.ParseError):
        return []  # no notes, or notes that cannot be read, still leave the slide
    _unwrap_alternate_content(page)
    lines = []
    for shape in page.iter(f"{_P}sp"):
        # The other shapes of a notes page hold its header, date, footer and slide number.
        placeholder = shape.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
        if placeholder is not None and placeholder.get("type") == "body":
            lines.extend(_plain_pptx_shapes(shape))
    return ["--- Speaker notes ---"] + lines if lines else []


def _add_diagram_text(slide, read_related):
    """Put the text of each SmartArt graphic, which is saved in a part of its own, in its frame on the slide.

    Works on ElementTree and lxml elements.
    """
    for graphic in list(slide.iter(f"{_A}graphicData")):
        ids = graphic.find(f"{_DGM}relIds")
        if ids is None:
            continue
        try:
            lines = _diagram_lines(ElementTree.fromstring(read_related(ids.get(f"{_R}dm"))))
        except (KeyError, ElementTree.ParseError):
            continue  # a graphic without its data still leaves the rest of the slide
        for line in lines:
            paragraph = graphic.makeelement(f"{_A}p", {})
            text = graphic.makeelement(f"{_A}t", {})
            text.text = line
            paragraph.append(text)
            graphic.append(paragraph)


def _diagram_lines(model):
    """The text of a SmartArt data model, each item followed by the items below it.

    The items are saved in the order they were added, their place is in the connections.
    """
    points = {point.get("modelId"): point for point in model.iter(f"{_DGM}pt")}
    below = {}
    for link in model.iter(f"{_DGM}cxn"):
        if link.get("type", "parOf") == "parOf":
            below.setdefault(link.get("srcId"), []).append((int(link.get("srcOrd", 0)), link.get("destId")))

    lines = []
    waiting = [key for key, point in points.items() if point.get("type") == "doc"]
    while waiting:
        key = waiting.pop()
        point = points.pop(key, None)
        if point is None:
            continue
        for paragraph in point.iter(f"{_A}p"):
            text = _plain_pptx_text(paragraph).strip()
            if text:
                lines.append(text)
        waiting.extend(child for _, child in sorted(below.get(key, ()), key=lambda link: link[0], reverse=True))
    return lines


def _unwrap_alternate_content(node):
    """Put one version of content saved in several, such as a shape with an equation, directly in *node*.

    python-pptx skips such shapes. Works on ElementTree and lxml elements.
    """
    children = []
    changed = False
    for child in node:
        _unwrap_alternate_content(child)
        if child.tag == f"{_MC}AlternateContent":
            children.extend(_version_to_read(child))
            changed = True
        else:
            children.append(child)
    if changed:
        node[:] = children


def _version_to_read(alternate):
    """The newest version with text. The versions for older programs, which come last, mostly repeat it."""
    versions = [v for v in alternate if v.tag in (f"{_MC}Choice", f"{_MC}Fallback")]
    for version in versions:
        # The older version of a new kind of chart is only a notice that it cannot be shown.
        if version.find(f"{_P}graphicFrame") is not None:
            return version
        if any((text.text or "").strip() for text in version.iter(f"{_A}t")):
            return version
    return versions[0] if versions else ()


def _plain_pptx_shapes(node):
    for child in node:
        if child.tag == f"{_A}tbl":
            for row in child.findall(f"{_A}tr"):
                # A merged cell's origin holds the text; the cells it covers add none.
                yield "\t".join(
                    "\n".join(_plain_pptx_text(p) for p in cell.iter(f"{_A}p")).strip()
                    for cell in row.findall(f"{_A}tc")
                    if cell.get("hMerge") not in ("1", "true") and cell.get("vMerge") not in ("1", "true")
                )
        elif child.tag == f"{_A}p":
            text = _plain_pptx_text(child).strip()
            if text:
                yield text
        else:
            yield from _plain_pptx_shapes(child)


def _plain_pptx_text(paragraph):
    return "".join(
        (node.text or "") if node.tag == f"{_A}t" else "\n"
        for node in paragraph.iter()
        if node.tag in (f"{_A}t", f"{_A}br")
    )


def iter_docx_body_text(document):
    """Yield paragraphs and table rows in body order, including content controls.

    Builds python-docx's block objects directly, which also works on versions
    that predate ``Document.iter_inner_content()``.
    """
    yield from _iter_docx_blocks(document.element.body, document)


def _iter_docx_blocks(container, parent):
    """Traverse paragraphs and tables in either a document body or a cell."""
    from docx.oxml.ns import qn
    from docx.table import Table, _Cell

    for element in container.iterchildren():
        if element.tag == qn("w:p"):
            yield _docx_paragraph_text(element, parent)
            for box in _docx_text_boxes(element):
                yield from _iter_docx_blocks(box, parent)
        elif element.tag == qn("w:sdt"):
            content = element.find(qn("w:sdtContent"))
            if content is not None:
                yield from _iter_docx_blocks(content, parent)
        elif element.tag == qn("w:tbl"):
            # Older python-docx versions slice a flat list into fixed-width rows,
            # so an omitted cell can pull text from the following row.
            table = Table(element, parent)
            yield from _docx_table_rows(element, lambda tc: _iter_docx_blocks(tc, _Cell(tc, table)))


def _docx_paragraph_text(element, parent):
    """Include text that Word wraps inside a paragraph, such as controls and fields, without changing the source."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    tags = (qn("w:sdt"), qn("w:fldSimple"), qn("w:ins"), qn("w:moveTo"),
            # Smart tags of older Word versions, and the text direction of bidirectional text.
            qn("w:smartTag"), qn("w:customXml"), qn("w:dir"), qn("w:bdo"),
            f"{_MC}AlternateContent")
    if any(element.find(".//" + tag) is not None for tag in tags):
        element = deepcopy(element)
        for control in list(element.iter(*tags)):
            parent_el = control.getparent()
            if parent_el is None:
                continue
            if control.tag == tags[0]:
                content = control.find(qn("w:sdtContent"))
            elif control.tag == f"{_MC}AlternateContent":
                content = _mc_chosen(control)
            else:
                content = control
            if content is not None:
                for child in list(content):
                    control.addprevious(child)
            parent_el.remove(control)
    return Paragraph(element, parent).text


def iter_pptx_shape_text(shapes):
    """Yield slide text, including table cells and nested groups, in shape order."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from iter_pptx_shape_text(shape.shapes)
        elif shape.has_table:
            for row in shape.table.rows:
                # A merged cell's origin owns the text; covered cells add none.
                yield "\t".join(cell.text for cell in row.cells if not cell.is_spanned)
        elif shape.has_text_frame:
            for paragraph in shape.text_frame.paragraphs:
                text = paragraph.text.strip()
                if text:
                    yield text
        else:
            yield from _plain_pptx_shapes(shape._element)  # SmartArt, see _add_diagram_text


def docx_blocks(file_path):
    """Paragraphs and table rows of a .docx in body order, then its notes, with python-docx when it is installed."""
    try:
        from docx import Document
    except ImportError:
        return _plain_docx_body(file_path)
    document = Document(file_path)
    notes = _number_docx_notes(document.element.body, file_path)
    return list(iter_docx_body_text(document)) + notes


def pptx_slides(file_path):
    """Lines of text per slide of a .pptx, each with its speaker notes, with python-pptx when it is installed."""
    try:
        from pptx import Presentation
    except ImportError:
        return pptx_slides_plain(file_path)
    try:
        presentation = Presentation(file_path)
    except SyntaxError:
        # python-pptx parses every part when it opens the file, so broken notes would take the slides with them.
        return pptx_slides_plain(file_path)
    slides = []
    for slide in presentation.slides:
        _unwrap_alternate_content(slide.element)
        _add_diagram_text(slide.element, lambda rel_id, part=slide.part: part.related_part(rel_id).blob)
        try:
            lines = list(iter_pptx_shape_text(slide.shapes))
        except Exception:
            # python-pptx fails on some shapes that were wrapped until now, such as ink.
            lines = list(_plain_pptx_shapes(slide.element))
        slides.append(lines + _speaker_notes(lambda part=slide.part: part.part_related_by(_NOTES_SLIDE).blob))
    return slides

def _sheet_rows(cached_sheet, formula_sheet):
    for cached_row, formula_row in zip(cached_sheet.iter_rows(), formula_sheet.iter_rows()):
        values = []
        for cached, source in zip(cached_row, formula_row):
            value = cached.value
            if value is None and source.data_type == "f":
                # openpyxl's array formulas store their source in .text.
                formula = getattr(source.value, "text", source.value)
                value = f"[Formula: {formula} (not calculated)]"
            values.append(str(value) if value is not None else "")
        yield values


@contextmanager
def spreadsheet_sheets(file_path, load_workbook):
    """Yield (sheet name, rows) pairs and close both read-only views on exit.

    Cached values win, including 0/False. A formula with no cached result is
    shown as its source, marked unevaluated; nothing is recalculated.
    """
    cached = load_workbook(file_path, read_only=True, data_only=True)
    try:
        formulas = load_workbook(file_path, read_only=True, data_only=False)
        try:
            # Some spreadsheet producers leave stale used-range metadata. In
            # read-only mode those bounds silently clip real XML cells, so let
            # both views stream their actual rows/columns before pairing them.
            for sheet in cached.worksheets:
                sheet.reset_dimensions()
                formulas[sheet.title].reset_dimensions()
            yield ((sheet.title, _sheet_rows(sheet, formulas[sheet.title])) for sheet in cached.worksheets)
        finally:
            formulas.close()
    finally:
        cached.close()


# Word, Excel and PowerPoint 97-2003 files are OLE2 compound files, not zip
# packages: python-docx / python-pptx report them as "Package not found" and
# openpyxl refuses them. They are not read; the tools say what the file is.
LEGACY_OFFICE_SUFFIXES = {".doc", ".xls", ".ppt"}
_OLE2_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_LEGACY_OFFICE_FORMATS = {
    ".doc": ("Word", ".docx"),
    ".xls": ("Excel", ".xlsx"),
    ".ppt": ("PowerPoint", ".pptx"),
}


def is_legacy_office(file_path, suffix):
    """Whether *file_path* is a 97-2003 Word, Excel or PowerPoint file.

    The content decides, not the name alone: a .docx saved as .doc is still
    read by the zip-package readers above.
    """
    if suffix not in LEGACY_OFFICE_SUFFIXES:
        return False
    try:
        with open(file_path, "rb") as f:
            return f.read(len(_OLE2_SIGNATURE)) == _OLE2_SIGNATURE
    except OSError:
        return False


def legacy_office_message(suffix):
    """What to tell the user about a 97-2003 file with this suffix."""
    app, modern = _LEGACY_OFFICE_FORMATS[suffix]
    return (
        f"This is a {app} 97-2003 file ({suffix}), which cannot be read directly. "
        f"Save it as {modern} (for example with File > Save As in {app}) and read that file instead."
    )
