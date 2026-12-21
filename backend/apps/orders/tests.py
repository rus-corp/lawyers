import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from django.core.files.base import ContentFile
from apps.categories.models import Category, Documents, Instructions
from apps.categories.sample_files import damaged_docx_bytes, docx_bytes
from .models import DocumentRequest
from .utils import RETRY_DELAYS, report_stuck_requests, send_document_to_email


@override_settings(PAYMENTS_ENABLED=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', EMAIL_HOST_USER='sender@example.com')
class DocumentDeliveryTests(TestCase):
  def setUp(self):
    # The check runs in a thread of its own on the site; here it is tested directly.
    background = patch('apps.orders.views.report_stuck_requests_in_background')
    background.start()
    self.addCleanup(background.stop)
    self.media = tempfile.TemporaryDirectory()
    self.addCleanup(self.media.cleanup)
    self.media_settings = override_settings(MEDIA_ROOT=self.media.name)
    self.media_settings.enable()
    self.addCleanup(self.media_settings.disable)
    self.client = APIClient()
    self.category = Category.objects.create(title='Category', slug='category')
    self.document = Documents.objects.create(
      title='Document', slug='document', price=500, category=self.category,
      file=SimpleUploadedFile('document.docx', docx_bytes()))
    self.data = {'description': str(self.document.pk), 'user_email': 'client@example.com'}

  @patch('apps.orders.serializers.create_payment')
  @patch('apps.orders.views.send_document_to_email.delay')
  def test_free_request_queues_delivery_without_payment(self, send, payment):
    response = self.client.post('/api/orders/', {**self.data, 'user_email': ' Client@Example.com '}, REMOTE_ADDR='10.0.0.1', HTTP_X_REAL_IP='203.0.113.5')
    self.assertEqual(response.status_code, 202)
    entry = DocumentRequest.objects.get()
    self.assertEqual((entry.email, entry.document, entry.document_title, entry.ip, entry.status, entry.paid),
                     ('client@example.com', self.document, 'Document', '203.0.113.5', DocumentRequest.QUEUED, False))
    send.assert_called_once_with(request_id=entry.pk)
    payment.assert_not_called()
    self.assertNotIn('confirmation_token', response.data)
    self.assertIn('client@example.com', response.data['message'])

  @patch('apps.orders.views.send_document_to_email.delay')
  def test_one_address_gets_three_letters_in_ten_minutes(self, send):
    codes = [self.client.post('/api/orders/', self.data).status_code for _ in range(4)]
    self.assertEqual(codes, [202, 202, 202, 429])
    self.assertEqual(send.call_count, 3)
    DocumentRequest.objects.update(created_at=timezone.now() - timedelta(minutes=11))
    self.assertEqual(self.client.post('/api/orders/', self.data).status_code, 202)

  @patch('apps.orders.views.send_document_to_email.delay')
  def test_one_visitor_is_limited_across_addresses(self, send):
    for number in range(20):
      self.assertEqual(self.client.post('/api/orders/', {**self.data, 'user_email': f'c{number}@example.com'}).status_code, 202)
    self.assertEqual(self.client.post('/api/orders/', {**self.data, 'user_email': 'other@example.com'}).status_code, 429)

  @patch('apps.orders.views.send_document_to_email.delay')
  def test_invalid_requests_do_not_send(self, send):
    for data in ({**self.data, 'user_email': 'invalid'}, {**self.data, 'description': '999999'}, {}):
      self.assertEqual(self.client.post('/api/orders/', data).status_code, 400)
    self.document.file.delete()
    self.assertEqual(self.client.post('/api/orders/', self.data).status_code, 400)
    send.assert_not_called()

  @patch('apps.orders.views.send_document_to_email.delay', side_effect=RuntimeError('Queue unavailable'))
  def test_queue_failure_returns_error(self, send):
    self.assertEqual(self.client.post('/api/orders/', self.data).status_code, 503)
    self.assertEqual(DocumentRequest.objects.get().status, DocumentRequest.FAILED)

  @override_settings(PAYMENTS_ENABLED=True)
  @patch('apps.orders.views.send_document_to_email.delay')
  @patch('apps.orders.serializers.create_payment', return_value={
    'id': 'payment-id', 'amount': {'value': '500'}, 'paid': False,
    'confirmation': {'confirmation_url': 'https://example.com/checkout'}})
  def test_paid_flow_is_preserved(self, payment, send):
    response = self.client.post('/api/orders/', {**self.data, 'price': 500})
    self.assertEqual(response.status_code, 201)
    self.assertEqual(response.data['confirmation_token'], 'https://example.com/checkout')
    payment.assert_called_once()
    send.assert_not_called()

  def test_config_tracks_server_setting(self):
    self.assertFalse(self.client.get('/api/orders/config/').data['payments_enabled'])
    with override_settings(PAYMENTS_ENABLED=True):
      self.assertTrue(self.client.get('/api/orders/config/').data['payments_enabled'])

  def test_free_email_includes_document_and_instructions(self):
    Instructions.objects.create(title='Instructions', category=self.category,
      file=SimpleUploadedFile('instructions.txt', b'instructions'))
    send_document_to_email(str(self.document.pk), 'client@example.com', paid=False)
    self.assertEqual(len(mail.outbox), 1)
    letter = mail.outbox[0]
    self.assertEqual(len(letter.attachments), 2)
    self.assertNotIn('за оплату', letter.body)
    self.assertEqual(letter.subject, 'Ваш документ: Document — ПРАВОДОК')
    self.assertIn('ПРАВОДОК', letter.from_email)
    self.assertIn('https://pravo-dok.ru/categories/category', letter.body)
    self.assertIn('инструкция по заполнению', letter.body)
    self.assertEqual(letter.alternatives[0][1], 'text/html')
    self.assertTrue(letter.extra_headers['Message-ID'].endswith('@pravo-dok.ru>'))
    # A task queued before the journal existed still leaves an entry.
    entry = DocumentRequest.objects.get()
    self.assertEqual((entry.email, entry.status, entry.attempts), ('client@example.com', DocumentRequest.SENT, 1))

  def test_paid_email_keeps_original_greeting(self):
    send_document_to_email(str(self.document.pk), 'client@example.com')
    self.assertIn('за оплату', mail.outbox[0].body)

  @patch('django.core.mail.backends.locmem.EmailBackend.send_messages', side_effect=[TimeoutError('handshake timed out'), OSError('refused'), 1])
  def test_temporary_mail_failure_is_retried(self, send):
    with self.assertLogs('django', level='INFO') as logs:
      result = send_document_to_email.apply(args=(str(self.document.pk), 'client@example.com'), kwargs={'paid': False})
    self.assertTrue(result.successful())
    self.assertEqual(send.call_count, 3)
    self.assertIn('Попытка 2 через 1 мин.', '\n'.join(logs.output))
    self.assertIn('Клиенту client@example.com отправлены документы', logs.output[-1])
    # The repeats belong to the same entry.
    entry = DocumentRequest.objects.get()
    self.assertEqual((entry.status, entry.attempts, entry.error), (DocumentRequest.SENT, 3, ''))

  @patch('django.core.mail.backends.locmem.EmailBackend.send_messages', side_effect=TimeoutError('handshake timed out'))
  def test_mail_failure_gives_up_and_tells_admin(self, send):
    with self.assertLogs('django', level='INFO') as logs:
      result = send_document_to_email.apply(args=(str(self.document.pk), 'client@example.com'))
    self.assertTrue(result.successful())
    # every attempt for the client, then one notification to the admin, which fails as well
    self.assertEqual(send.call_count, len(RETRY_DELAYS) + 2)
    self.assertTrue(any('не отправлены handshake timed out' in line for line in logs.output))
    self.assertIn('Не удалось уведомить администратора', logs.output[-1])
    entry = DocumentRequest.objects.get()
    self.assertEqual((entry.status, entry.attempts, entry.error),
                     (DocumentRequest.FAILED, len(RETRY_DELAYS) + 1, 'handshake timed out'))

  def test_missing_file_is_not_retried(self):
    self.document.file.delete()
    with self.assertLogs('django', level='ERROR') as logs:
      send_document_to_email.apply(args=(str(self.document.pk), 'client@example.com'))
    self.assertIn('нет файла документа', logs.output[0])
    self.assertEqual([message.to for message in mail.outbox], [['info@pravo-dok.ru']])
    self.assertEqual(DocumentRequest.objects.get().status, DocumentRequest.FAILED)

  @patch('apps.orders.utils.time.sleep')
  @patch('django.core.mail.backends.locmem.EmailBackend.open', side_effect=[TimeoutError('handshake timed out'), None])
  def test_stalled_connection_is_retried_at_once(self, connect, sleep):
    result = send_document_to_email.apply(args=(str(self.document.pk), 'client@example.com'))
    self.assertTrue(result.successful())
    self.assertEqual(connect.call_count, 2)
    self.assertEqual([message.to for message in mail.outbox], [['client@example.com']])

  def test_entry_is_sent_once(self):
    entry = DocumentRequest.objects.create(email='client@example.com', document=self.document, document_title='Document')
    send_document_to_email(request_id=entry.pk)
    send_document_to_email(request_id=entry.pk)
    self.assertEqual(len(mail.outbox), 1)
    entry.refresh_from_db()
    self.assertEqual(entry.status, DocumentRequest.SENT)
    self.assertIsNotNone(entry.sent_at)

  def test_removed_document_is_reported(self):
    entry = DocumentRequest.objects.create(email='client@example.com', document=None, document_title='Old document')
    with self.assertLogs('django', level='ERROR'):
      send_document_to_email(request_id=entry.pk)
    entry.refresh_from_db()
    self.assertEqual(entry.status, DocumentRequest.FAILED)
    self.assertEqual([message.to for message in mail.outbox], [['info@pravo-dok.ru']])

  def test_stuck_letters_are_reported_once(self):
    stuck = DocumentRequest.objects.create(email='late@example.com', document=self.document, document_title='Document')
    DocumentRequest.objects.filter(pk=stuck.pk).update(created_at=timezone.now() - timedelta(minutes=6))
    DocumentRequest.objects.create(email='fresh@example.com', document=self.document, document_title='Document')
    report_stuck_requests()
    report_stuck_requests()
    self.assertEqual(len(mail.outbox), 1)
    self.assertIn('late@example.com', mail.outbox[0].body)
    self.assertNotIn('fresh@example.com', mail.outbox[0].body)

  @patch('apps.orders.admin.send_document_to_email.delay')
  def test_admin_sends_again(self, send):
    entry = DocumentRequest.objects.create(
      email='client@example.com', document=self.document, document_title='Document', status=DocumentRequest.FAILED)
    admin_user = get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password')
    self.client.force_login(admin_user)
    response = self.client.post('/admin/orders/documentrequest/', {'action': 'send_again', '_selected_action': [entry.pk]})
    self.assertEqual(response.status_code, 302)
    repeat = DocumentRequest.objects.exclude(pk=entry.pk).get()
    send.assert_called_once_with(request_id=repeat.pk)
    self.assertEqual(self.client.get('/admin/orders/documentrequest/').status_code, 200)
    self.assertEqual(self.client.get(f'/admin/orders/documentrequest/{entry.pk}/change/').status_code, 200)

  def damage_document(self):
    self.document.file.save('document.docx', ContentFile(damaged_docx_bytes()))

  @patch('apps.orders.views.notify_admin_in_background')
  @patch('apps.orders.views.send_document_to_email.delay')
  def test_damaged_document_is_refused_and_reported_once(self, send, notify):
    self.damage_document()
    for email in ('first@example.com', 'second@example.com'):
      response = self.client.post('/api/orders/', {**self.data, 'user_email': email})
      self.assertEqual(response.status_code, 409)
      self.assertIn('временно недоступен', response.data['message'])
    send.assert_not_called()
    notify.assert_called_once()
    self.assertIn('/admin/categories/documents/', notify.call_args.args[0])
    entries = DocumentRequest.objects.order_by('pk')
    self.assertEqual([entry.email for entry in entries], ['first@example.com', 'second@example.com'])
    self.assertTrue(all(entry.status == DocumentRequest.FAILED and entry.error.startswith('Файл повреждён') for entry in entries))

  def test_task_does_not_send_a_damaged_file(self):
    self.damage_document()
    entry = DocumentRequest.objects.create(email='client@example.com', document=self.document, document_title='Document')
    with self.assertLogs('django', level='ERROR'):
      send_document_to_email(request_id=entry.pk)
    entry.refresh_from_db()
    self.assertEqual(entry.status, DocumentRequest.FAILED)
    self.assertEqual([message.to for message in mail.outbox], [['info@pravo-dok.ru']])

  def test_damaged_instruction_is_left_out(self):
    Instructions.objects.create(title='Instructions', category=self.category,
      file=SimpleUploadedFile('instructions.docx', damaged_docx_bytes()))
    with self.assertLogs('django', level='ERROR'):
      send_document_to_email(str(self.document.pk), 'client@example.com', paid=False)
    letter = mail.outbox[0]
    self.assertEqual(len(letter.attachments), 1)
    self.assertNotIn('инструкция по заполнению', letter.body)

