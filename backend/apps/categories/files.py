"""Checks that a Word file can be opened: a .docx is a zip archive, and a damaged one reaches nobody."""

import os
import zipfile

WORD_EXTENSIONS = ('.docx', '.docm', '.dotx', '.dotm')


def docx_problem(file, name: str) -> str | None:
  """Why the Word file cannot be opened, in words for the admin panel; None when it is fine.

  `file` is a path or an open binary file. Files of other kinds (.doc, .pdf) are not checked.
  """
  opened = isinstance(file, (str, os.PathLike))
  handle = open(file, 'rb') if opened else file
  try:
    handle.seek(0)
    head = handle.read(2)
    handle.seek(0)
    if head != b'PK':
      return 'это не файл Word (.docx)' if name.lower().endswith(WORD_EXTENSIONS) else None
    with zipfile.ZipFile(handle) as archive:
      damaged = archive.testzip()
      if damaged:
        return f'испорчена часть {damaged}'
      if name.lower().endswith(WORD_EXTENSIONS) and 'word/document.xml' not in archive.namelist():
        return 'в архиве нет текста документа'
  except Exception as e:
    # zipfile reports a damaged archive in several ways: bad headers, wrong sums, cut-off data.
    return f'архив повреждён ({e})'
  finally:
    if opened:
      handle.close()
    else:
      handle.seek(0)
  return None


BROKEN_FILE = 'Файл повреждён'


def broken_file_message(problem: str) -> str:
  return f'{BROKEN_FILE}: {problem}. Word не сможет его открыть — загрузите исходный документ.'
