from yookassa import Payment, Configuration
from celery import shared_task
import threading
import time
import uuid
from datetime import timedelta
from email.utils import make_msgid
from urllib.parse import urlparse
from django.core.mail import EmailMessage, EmailMultiAlternatives, get_connection
from django.conf import settings
from django.db import connection as db_connection
from django.utils import timezone
from django.utils.html import escape

import logging
logger = logging.getLogger('django')

from apps.categories.files import BROKEN_FILE, docx_problem
from apps.categories.models import Documents, Instructions
from .models import DocumentRequest

Configuration.account_id = settings.YOOKASSA_SHOP_ID
Configuration.secret_key = settings.YOOKASSA_SECRET_KEY



def create_payment(amount: int, client_email: str, document_name: str, description: int):
  idempotence_key = str(uuid.uuid4())
  try:
    payment = Payment.create({
      "amount" : {
        "value": str(amount),
        "currency": "RUB"
      },
      "confirmation": {
        "type": "redirect",
        "return_url": 'https://pravo-dok.ru/payment_page/success',
      },
      "capture": True,
      "receipt": {
        "customer": {
          "email": client_email
        },
        "items": [
          {
            "description": f"Проект документа '{document_name[:100]}'",
            "quantity": 1.000,
            "amount": {
              "value": str(amount),
              "currency": "RUB"
            },
            "vat_code": 9,
            "payment_mode": "full_prepayment",
            "payment_subject": "service"
          }
        ]
      }
    }, idempotence_key)
    return payment
  except Exception as e:
    print(f"Error creating payment: {e}")
  


# Pauses before repeated attempts to reach the mail server. Each stays under the broker's
# one-hour visibility timeout, otherwise a delayed task could run twice and send two letters.
RETRY_DELAYS = [60, 300, 900, 1800, 1800]
# The first connection to the mail server after a pause sometimes stalls in the TLS handshake,
# while the next one goes through at once.
CONNECT_ATTEMPTS = 3


def open_mail_connection():
  connection = get_connection()
  for attempt in range(CONNECT_ATTEMPTS):
    try:
      connection.open()
      return connection
    except OSError as e:
      if attempt == CONNECT_ATTEMPTS - 1:
        raise
      logger.warning(f'Почтовый сервер не ответил ({e}), подключаюсь ещё раз')
      time.sleep(2)


def notify_admin(text: str):
  try:
    connection = open_mail_connection()
    try:
      connection.send_messages([EmailMessage(
        subject="Документ",
        body=text,
        from_email=settings.EMAIL_HOST_USER,
        to=['info@pravo-dok.ru']
      )])
    finally:
      connection.close()
  except Exception as e:
    logger.error(f'Не удалось уведомить администратора: {text} ({e})')


SITE_NAME = 'ПРАВОДОК'
CONTACT_EMAIL = 'info@pravo-dok.ru'


def sender():
  """The site's name next to the address, so the letter does not arrive from a bare mailbox."""
  # Django encodes the Cyrillic name when it builds the headers.
  return f'{SITE_NAME} <{settings.EMAIL_HOST_USER}>' if settings.EMAIL_HOST_USER else None


def build_letter(document, client_email: str, paid: bool, with_instructions: bool):
  page_url = settings.SITE_URL + (document.category.get_url() if document.category else '')
  greeting = 'Благодарим вас за оплату.' if paid else 'Благодарим вас за обращение.'
  contents = 'документ в формате Word (.docx) и инструкция по заполнению' if with_instructions else 'документ в формате Word (.docx)'
  text = f"""Здравствуйте!

{greeting} Во вложении — {contents}:
«{document.title}»

Страница документа: {page_url}

Если возникнут вопросы по содержанию или понадобится помощь, ответьте на это письмо.

С уважением,
{SITE_NAME}
{CONTACT_EMAIL}
{settings.SITE_URL}
"""
  html = f"""<!DOCTYPE html>
<html lang="ru"><body style="margin:0;padding:24px;background:#ffffff;font-family:Arial,Helvetica,sans-serif;color:#1C1915;font-size:15px;line-height:1.6">
<p>Здравствуйте!</p>
<p>{escape(greeting)} Во вложении — {escape(contents)}:</p>
<p style="font-size:17px;font-weight:bold">«<a href="{escape(page_url)}" style="color:#1B4FD8">{escape(document.title)}</a>»</p>
<p>Если возникнут вопросы по содержанию или понадобится помощь, ответьте на это письмо.</p>
<p style="margin-top:32px;color:#6A6662">С уважением,<br>{SITE_NAME}<br>
<a href="mailto:{CONTACT_EMAIL}" style="color:#6A6662">{CONTACT_EMAIL}</a><br>
<a href="{escape(settings.SITE_URL)}" style="color:#6A6662">{escape(urlparse(settings.SITE_URL).hostname or '')}</a></p>
</body></html>
"""
  letter = EmailMultiAlternatives(
    subject=f'Ваш документ: {document.title} — {SITE_NAME}',
    body=text,
    from_email=sender(),
    to=[client_email],
    # The site's own domain instead of the container's host name, which spam filters count against.
    headers={'Message-ID': make_msgid(domain=urlparse(settings.SITE_URL).hostname)},
  )
  letter.attach_alternative(html, 'text/html')
  return letter


def instruction_files(document):
  categories = document.category.get_ancestors(include_self=True) if document.category else []
  return [
    instruction
    for category in categories
    for instruction in Instructions.objects.filter(category__slug=category.slug)
    if instruction.file
  ]


def file_problem(stored_file):
  """Why a stored Word file cannot be opened, or None; a missing file counts too."""
  try:
    return docx_problem(stored_file.path, stored_file.name)
  except OSError as e:
    return f'файла нет на сервере ({e})'


def admin_document_url(document):
  return f'{settings.SITE_URL}/admin/categories/documents/{document.pk}/change/'


def save_request(entry, **fields):
  for name, value in fields.items():
    setattr(entry, name, value)
  entry.save(update_fields=list(fields))


def find_request(request_id, document_id, client_email, paid):
  if request_id is not None:
    return DocumentRequest.objects.filter(pk=request_id).select_related('document__category').first()
  # Tasks queued before the journal existed carry the document and the address themselves.
  document = Documents.objects.filter(id=document_id).first() if document_id else None
  return DocumentRequest.objects.create(
    email=client_email, document=document, paid=paid,
    document_title=document.title if document else f'Документ с id {document_id}')


@shared_task(bind=True, max_retries=len(RETRY_DELAYS))
def send_document_to_email(self, document_id: str | None = None, client_email: str | None = None,
                           paid: bool = True, request_id: int | None = None):
  entry = find_request(request_id, document_id, client_email, paid)
  if entry is None:
    logger.error(f'Нет записи журнала {request_id} для отправки документа')
    return
  if entry.status == DocumentRequest.SENT:
    # A task delivered twice by the broker does not send a second letter.
    return
  client_email = entry.email
  document = entry.document
  if not document:
    logger.error(f'Не найден документ «{entry.document_title}» для клиента {client_email}')
    save_request(entry, status=DocumentRequest.FAILED, error='Документ не найден')
    notify_admin(f"Не найден документ «{entry.document_title}»! Отправьте на почту клиенту {client_email}")
    return
  problem = file_problem(document.file) if document.file else None
  if problem and not problem.startswith('файла нет'):
    # A damaged file is not sent: the client could not open it. A missing one is reported below.
    logger.error(f'Документ {document.pk} клиенту {client_email} не отправлен: файл повреждён ({problem})')
    save_request(entry, status=DocumentRequest.FAILED, error=f'{BROKEN_FILE}: {problem}')
    notify_admin(
      f'Не отправил клиенту {client_email} документ «{document.title}»: файл повреждён ({problem}).\n'
      f'Загрузите исправный файл: {admin_document_url(document)}\n'
      'Потом отправьте письмо ещё раз из журнала отправок.')
    return
  instructions = []
  for instruction in instruction_files(document):
    instruction_problem = file_problem(instruction.file)
    if instruction_problem:
      logger.error(f'Инструкция {instruction.pk} не приложена к письму клиенту {client_email}: {instruction_problem}')
    else:
      instructions.append(instruction)
  email = build_letter(document, client_email, entry.paid, with_instructions=bool(instructions))
  for instruction in instructions:
    try:
      email.attach_file(instruction.file.path)
    except Exception as e:
      logger.error(f'Инструкция {instruction.pk} не приложена к письму клиенту {client_email}: {e}')
  try:
    email.attach_file(document.file.path)
  except Exception as e:
    # A missing file will not appear by itself, so there is nothing to retry.
    logger.error(f'Документы клиенту {client_email} не отправлены: нет файла документа {document.pk} ({e})')
    save_request(entry, status=DocumentRequest.FAILED, error=f'Нет файла документа: {e}')
    notify_admin(f"Не смог отправить письмо клиенту {client_email}: нет файла документа {document.pk}")
    return
  try:
    # Nothing has been sent while connecting, so only this step is retried on the spot.
    connection = open_mail_connection()
    try:
      connection.send_messages([email])
    finally:
      connection.close()
  except OSError as e:
    # Timeouts, refused connections and SMTP errors are usually temporary.
    attempt = self.request.retries
    if attempt < self.max_retries:
      delay = RETRY_DELAYS[attempt]
      save_request(entry, attempts=attempt + 1, error=str(e))
      logger.warning(f'Документы клиенту {client_email} не отправлены: {e}. Попытка {attempt + 2} через {delay // 60} мин.')
      raise self.retry(exc=e, countdown=delay, args=(), kwargs={'request_id': entry.pk})
    save_request(entry, status=DocumentRequest.FAILED, attempts=attempt + 1, error=str(e))
    logger.error(f'Документы клиенту {client_email} не отправлены {e}')
    notify_admin(f"Не смог отправить письмо клиенту {client_email}")
    return
  save_request(entry, status=DocumentRequest.SENT, sent_at=timezone.now(), attempts=entry.attempts + 1, error='')
  logger.info(f'Клиенту {client_email} отправлены документы: {document.pk} «{document.title}»')


# A letter waits in the queue for seconds; minutes mean the worker or Redis is down.
STUCK_AFTER = timedelta(minutes=5)


def report_stuck_requests():
  stuck = list(DocumentRequest.objects
    .filter(status=DocumentRequest.QUEUED, stuck_reported=False, created_at__lt=timezone.now() - STUCK_AFTER)
    .order_by('created_at')[:30])
  if not stuck:
    return
  DocumentRequest.objects.filter(pk__in=[entry.pk for entry in stuck]).update(stuck_reported=True)
  lines = '\n'.join(
    f'{timezone.localtime(entry.created_at):%d.%m %H:%M} {entry.email}: {entry.document_title}' for entry in stuck)
  notify_admin(
    'Письма с документами больше 5 минут ждут в очереди. Проверьте celery_worker и redis '
    f'(docker compose ps, docker logs celery_worker).\n\n{lines}')


def in_background(task, *args):
  """Runs beside the request, so the visitor does not wait for the mail server."""
  def run():
    try:
      task(*args)
    except Exception:
      logger.exception(f'Фоновая задача {task.__name__} не выполнена')
    finally:
      # The thread has a database connection of its own.
      db_connection.close()
  threading.Thread(target=run, daemon=True).start()


def report_stuck_requests_in_background():
  in_background(report_stuck_requests)


def notify_admin_in_background(text: str):
  in_background(notify_admin, text)
