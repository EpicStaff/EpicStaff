"""Small documents and packages built with the standard library only.

The suite ships no binary fixtures: a PDF, a DOCX and a Python wheel are all just bytes with a
known layout, so tests build them on the spot. The File Extractor node (pdfplumber, python-docx)
reads the first two; the sandbox's custom-library upload takes the wheel.
"""

import io
import zipfile

PDF_FONT_SIZE = 14


def build_pdf(text: str) -> bytes:
    """A one-page PDF whose only content is `text` in the standard Helvetica font.

    The cross-reference table is computed, so strict readers accept it. `text` must not
    contain parentheses or backslashes, which would need escaping in a PDF string.
    """
    if any(character in text for character in "()\\"):
        raise ValueError("build_pdf takes text without parentheses or backslashes")
    stream = f"BT /F1 {PDF_FONT_SIZE} Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    document = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(document))
        document += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    cross_reference_offset = len(document)
    document += f"xref\n0 {len(objects) + 1}\n".encode()
    document += b"0000000000 65535 f \n"
    for offset in offsets:
        document += f"{offset:010d} 00000 n \n".encode()
    document += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{cross_reference_offset}\n%%EOF\n"
    ).encode()
    return bytes(document)


def build_docx(paragraphs: list[str]) -> bytes:
    """A DOCX with one paragraph per entry of `paragraphs` (plain XML-safe text)."""
    body = "".join(f"<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>" for paragraph in paragraphs)
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def build_wheel(distribution: str, version: str, module_source: str) -> tuple[str, bytes]:
    """A pure-Python wheel with one module, `<distribution with _>.py`, holding `module_source`.

    Returns:
        The wheel's file name and its bytes. `distribution` must be a normalized name with
        underscores (`my_package`), which is both the wheel's and the module's name.
    """
    file_name = f"{distribution}-{version}-py3-none-any.whl"
    dist_info = f"{distribution}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {distribution}\nVersion: {version}\n"
    wheel_info = "Wheel-Version: 1.0\nGenerator: e2e\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    files = {
        f"{distribution}.py": module_source,
        f"{dist_info}/METADATA": metadata,
        f"{dist_info}/WHEEL": wheel_info,
    }
    # RECORD lists every file but itself; hashes may be left empty (PEP 376).
    record = "".join(f"{name},,\n" for name in files) + f"{dist_info}/RECORD,,\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        archive.writestr(f"{dist_info}/RECORD", record)
    return file_name, buffer.getvalue()
