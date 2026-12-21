"""A minimal valid .docx for tests and checks."""

import io
import zipfile

CONTENT_TYPES = (
  '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
  '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
  '<Default Extension="xml" ContentType="application/xml"/>'
  '<Override PartName="/word/document.xml" '
  'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
RELS = (
  '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
  '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
  'Target="word/document.xml"/></Relationships>')


def docx_bytes(text: str = 'Документ') -> bytes:
  body = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
  buffer = io.BytesIO()
  with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
    archive.writestr('[Content_Types].xml', CONTENT_TYPES)
    archive.writestr('_rels/.rels', RELS)
    archive.writestr('word/document.xml', body)
  return buffer.getvalue()


def damaged_docx_bytes() -> bytes:
  """The same file with a few bytes changed inside its first part, as on the server: the archive still opens."""
  data = bytearray(docx_bytes())
  # The first part's data starts after its 30-byte header and its name, "[Content_Types].xml".
  for offset in range(60, 64):
    data[offset] ^= 0xFF
  return bytes(data)
