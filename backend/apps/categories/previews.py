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
CONVERT_ATTEMPTS = 2


class PreviewError(Exception):
  """The file could not be drawn; the message says why, in words for the admin panel."""


def render_first_page(path: str) -> Image.Image:
  with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    # A copy with a plain name: LibreOffice names its output after the input.
    source = work / f'document{Path(path).suffix.lower() or ".docx"}'
    shutil.copyfile(path, source)
    pdf = work / 'document.pdf'
    # LibreOffice reports success even when it wrote no PDF. On the server this happened to valid files
    # that converted fine a moment later, so a missing PDF gets one more try with a fresh profile.
    for attempt in range(CONVERT_ATTEMPTS):
      converted = subprocess.run(
        # A profile of its own per run, so parallel conversions do not lock each other out.
        ['soffice', f'-env:UserInstallation=file://{work}/profile{attempt}', '--headless', '--norestore',
         '--convert-to', 'pdf', '--outdir', str(work), str(source)],
        capture_output=True, text=True, timeout=CONVERT_TIMEOUT)
      if pdf.exists() and pdf.stat().st_size > 0:
        break
    else:
      details = (converted.stderr or converted.stdout).strip()[-300:]
      raise PreviewError(
        f'LibreOffice не сделал PDF из файла {Path(path).name}. Если файл открывается в Word, '
        'пересоздайте превью позже действием в списке документов'
        + (f' ({details})' if details else ''))
    drawn = subprocess.run(
      ['pdftoppm', '-f', '1', '-l', '1', '-r', '150', '-png', '-singlefile', str(pdf), str(work / 'page')],
      capture_output=True, text=True, timeout=60)
    if drawn.returncode != 0:
      raise PreviewError(f'Не удалось нарисовать первую страницу: {drawn.stderr.strip()[-300:]}')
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
  storage = document.preview_image.storage
  old_name = document.preview_image.name
  # Named by the document's id: slugs run past 90 characters, and the name has to fit the column.
  name = storage.save(f'previews/{document.pk}.webp', ContentFile(data),
                      max_length=document.preview_image.field.max_length)
  try:
    # A plain update: a new picture is not a change of the page for the sitemap.
    type(document).objects.filter(pk=document.pk).update(preview_image=name, preview_width=width, preview_height=height)
  except Exception:
    # The picture is not recorded, so it would only take up space.
    storage.delete(name)
    raise
  if old_name and old_name != name:
    storage.delete(old_name)


def unused_previews(documents) -> list[str]:
  """Pictures in the previews folder that no document points to: left by failed or replaced runs."""
  storage = documents.model._meta.get_field('preview_image').storage
  if not storage.exists('previews'):
    return []
  used = set(documents.exclude(preview_image='').values_list('preview_image', flat=True))
  return [f'previews/{name}' for name in storage.listdir('previews')[1] if f'previews/{name}' not in used]
