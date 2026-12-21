import logging

from celery import shared_task

from .models import Documents
from .previews import make_preview

logger = logging.getLogger('django')


@shared_task
def make_document_preview(document_id: int):
  document = Documents.objects.filter(pk=document_id).first()
  if not document or not document.file:
    return
  try:
    make_preview(document)
  except Exception as e:
    logger.error(f'Превью документа {document_id} не создано: {e}')
    return
  logger.info(f'Превью документа {document_id} создано')
