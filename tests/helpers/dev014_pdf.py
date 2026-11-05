"""Small in-memory synthetic PDFs with actual Unicode text, no external assets.

This directory intentionally has no __init__.py: existing pytest imports remain
unchanged. Glyph IDs are mapped by a real ToUnicode CMap, including Chinese and
non-BMP characters. These fixtures test extraction, not visual font rendering.
"""

import io

from pypdf import PdfWriter
from pypdf.actions import JavaScript
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)


def synthetic_pdf(
    pages: list[str | None],
    *,
    title: str | None = None,
    password: str | None = None,
    javascript: bool = False,
    attachment: bool = False,
    compressed: bool = False,
    image_only: bool = False,
    annotation_action: str | None = None,
    file_annotation: bool = False,
) -> bytes:
    writer = PdfWriter()
    chars = sorted(set("".join(text or "" for text in pages)))
    ids = {char: number for number, char in enumerate(chars, 1)}
    mappings = "\n".join(
        f"<{number:04X}> <{char.encode('utf-16-be').hex().upper()}>" for char, number in ids.items()
    )
    # Keep each bfchar block within the PDF CMap's 100-entry limit.
    lines = mappings.splitlines()
    blocks = "\n".join(
        f"{len(lines[start : start + 100])} beginbfchar\n"
        + "\n".join(lines[start : start + 100])
        + "\nendbfchar"
        for start in range(0, len(lines), 100)
    )
    cmap = DecodedStreamObject()
    cmap.set_data(
        (
            "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /VkaSynthetic def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
            + blocks
            + "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
        ).encode("ascii")
    )
    descendant = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/CIDFontType2"),
            NameObject("/BaseFont"): NameObject("/VkaSynthetic"),
            NameObject("/CIDSystemInfo"): DictionaryObject(
                {
                    NameObject("/Registry"): TextStringObject("Adobe"),
                    NameObject("/Ordering"): TextStringObject("Identity"),
                    NameObject("/Supplement"): NumberObject(0),
                }
            ),
        }
    )
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type0"),
            NameObject("/BaseFont"): NameObject("/VkaSynthetic"),
            NameObject("/Encoding"): NameObject("/Identity-H"),
            NameObject("/DescendantFonts"): ArrayObject([writer._add_object(descendant)]),
            NameObject("/ToUnicode"): writer._add_object(cmap),
        }
    )
    font_ref = writer._add_object(font)
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        if annotation_action or file_annotation:
            annotation = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Annot"),
                    NameObject("/Subtype"): NameObject(
                        "/FileAttachment" if file_annotation else "/Link"
                    ),
                    NameObject("/Rect"): ArrayObject([NumberObject(0)] * 4),
                }
            )
            if annotation_action:
                annotation[NameObject("/A")] = DictionaryObject(
                    {
                        NameObject("/S"): NameObject(annotation_action),
                        NameObject("/URI"): TextStringObject("https://synthetic.invalid/"),
                        NameObject("/JS"): TextStringObject("synthetic-never-execute"),
                    }
                )
            page[NameObject("/Annots")] = ArrayObject([writer._add_object(annotation)])
        if image_only:
            image = DecodedStreamObject()
            image.update(
                {
                    NameObject("/Type"): NameObject("/XObject"),
                    NameObject("/Subtype"): NameObject("/Image"),
                    NameObject("/Width"): NumberObject(1),
                    NameObject("/Height"): NumberObject(1),
                    NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
                    NameObject("/BitsPerComponent"): NumberObject(8),
                }
            )
            image.set_data(b"\xff\xff\xff")
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/XObject"): DictionaryObject(
                        {NameObject("/Im0"): writer._add_object(image)}
                    )
                }
            )
            drawing = DecodedStreamObject()
            drawing.set_data(b"q 100 0 0 100 72 72 cm /Im0 Do Q\n")
            page[NameObject("/Contents")] = writer._add_object(drawing)
            continue
        if text is None:
            continue
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F0"): font_ref})}
        )
        content = DecodedStreamObject()
        glyphs = "".join(f"{ids[char]:04X}" for char in text)
        content.set_data(f"BT /F0 12 Tf 72 720 Td <{glyphs}> Tj ET\n".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(content)
        if compressed:
            page.compress_content_streams()
    if title is not None:
        writer.add_metadata({"/Title": title})
    if javascript:
        writer.add_open_action(JavaScript("app.alert('synthetic-script-must-not-execute')"))
    if attachment:
        writer.add_attachment("synthetic.txt", b"synthetic-attachment-must-not-be-read")
    if password is not None:
        writer.encrypt(password)
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def synthetic_graph_pdf(
    graph: str,
    *,
    action: str | None = "/JavaScript",
    additional: bool = False,
    chained: bool = False,
    cycle: bool = False,
    count: int = 3,
) -> bytes:
    """Actual field/widget or outline objects, never executing their actions.

    `orphan` omits the AcroForm root to require following the widget's Parent.
    `outline-child` places the final item under First rather than Next.
    All identities/back-references survive serialization and strict rereading.
    """
    writer = PdfWriter(clone_from=io.BytesIO(synthetic_pdf(["合成正文"])))
    nodes = [DictionaryObject() for _ in range(count)]
    refs = [writer._add_object(node) for node in nodes]
    if graph in {"field", "orphan"}:
        for index, node in enumerate(nodes):
            node[NameObject("/FT")] = NameObject("/Tx")
            node[NameObject("/T")] = TextStringObject(f"fixture-{index}")
            if index:
                node[NameObject("/Parent")] = refs[index - 1]
                nodes[index - 1][NameObject("/Kids")] = ArrayObject([refs[index]])
        widget = DictionaryObject(
            {
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/Parent"): refs[-1],
                NameObject("/Rect"): ArrayObject([NumberObject(0)] * 4),
            }
        )
        widget_ref = writer._add_object(widget)
        nodes[-1][NameObject("/Kids")] = ArrayObject([widget_ref] + ([refs[0]] if cycle else []))
        writer.pages[0][NameObject("/Annots")] = ArrayObject([widget_ref])
        if graph == "field":
            writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
                {NameObject("/Fields"): ArrayObject([refs[0]])}
            )
    elif graph in {"outline", "outline-child"}:
        root = DictionaryObject({NameObject("/Type"): NameObject("/Outlines")})
        root_ref = writer._add_object(root)
        root[NameObject("/First")] = refs[0]
        root[NameObject("/Last")] = refs[-1] if graph == "outline" else refs[0]
        for index, node in enumerate(nodes):
            node[NameObject("/Title")] = TextStringObject(f"fixture-{index}")
            node[NameObject("/Parent")] = root_ref
            if index:
                key = "/Next" if graph == "outline" else "/First"
                nodes[index - 1][NameObject(key)] = refs[index]
                if graph == "outline":
                    node[NameObject("/Prev")] = refs[index - 1]
                else:
                    node[NameObject("/Parent")] = refs[index - 1]
        if cycle:
            nodes[-1][NameObject("/Next")] = refs[0]
        writer._root_object[NameObject("/Outlines")] = root_ref
    else:
        raise ValueError("unknown synthetic graph")
    if action:
        activity = DictionaryObject({NameObject("/S"): NameObject(action)})
        if action == "/JavaScript":
            activity[NameObject("/JS")] = TextStringObject("SYNTHETIC_SECRET_JS")
        elif action == "/URI":
            activity[NameObject("/URI")] = TextStringObject("https://synthetic.invalid/")
        elif action == "/GoTo":
            activity[NameObject("/D")] = ArrayObject(
                [writer.pages[0].indirect_reference, NameObject("/Fit")]
            )
        if chained:
            activity[NameObject("/Next")] = DictionaryObject(
                {
                    NameObject("/S"): NameObject("/JavaScript"),
                    NameObject("/JS"): TextStringObject("SYNTHETIC_SECRET_JS"),
                }
            )
        if additional:
            nodes[-1][NameObject("/AA")] = DictionaryObject({NameObject("/K"): activity})
        else:
            nodes[-1][NameObject("/A")] = activity
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
