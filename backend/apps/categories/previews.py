"""A picture of a document's first page: docx → PDF with LibreOffice, first page → WebP."""

import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from PIL import Image

MAX_BYTES = 100 * 1024
# Tried in turn until the picture fits MAX_BYTES; text stays readable down to the last step.
WIDTHS = (800, 680, 560)
QUALITIES = (80, 70, 60, 50)
CONVERT_TIMEOUT = 150


def render_first_page(path: str) -> Image.Image:
  with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    # A copy with a plain name: LibreOffice names its output after the input.
    source = work / f'document{Path(path).suffix.lower() or ".docx"}'
    shutil.copyfile(path, source)
    subprocess.run(
      # A profile of its own per run, so parallel conversions do not lock each other out.
      ['soffice', f'-env:UserInstallation=file://{work}/profile', '--headless', '--norestore',
       '--convert-to', 'pdf', '--outdir', str(work), str(source)],
      check=True, capture_output=True, timeout=CONVERT_TIMEOUT)
    subprocess.run(
      ['pdftoppm', '-f', '1', '-l', '1', '-r', '150', '-png', '-singlefile', str(work / 'document.pdf'), str(work / 'page')],
      check=True, capture_output=True, timeout=60)
    with Image.open(work / 'page.png') as page:
      return page.convert('RGB')


def encode_webp(image: Image.Image) -> tuple[bytes, int, int]:
  for width in WIDTHS:
    scaled = image if image.width <= width else image.resize(
      (width, round(image.height * width / image.width)), Image.Resampling.LANCZOS)
    for quality in QUALITIES:
      buffer = BytesIO()
      scaled.save(buffer, 'WEBP', quality=quality, method=6)
      if buffer.tell() <= MAX_BYTES:
        return buffer.getvalue(), scaled.width, scaled.height
  return buffer.getvalue(), scaled.width, scaled.height


def make_preview(document) -> None:
  data, width, height = encode_webp(render_first_page(document.file.path))
  old_name = document.preview_image.name
  name = document.preview_image.storage.save(f'previews/{document.slug or document.pk}.webp', ContentFile(data))
  # A plain update: a new picture is not a change of the page for the sitemap.
  type(document).objects.filter(pk=document.pk).update(preview_image=name, preview_width=width, preview_height=height)
  if old_name and old_name != name:
    document.preview_image.storage.delete(old_name)
