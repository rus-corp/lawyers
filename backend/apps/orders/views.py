import ipaddress
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework import generics, status
from rest_framework.response import Response

import logging
logger = logging.getLogger('django')

from apps.categories.models import Documents
from .models import DocumentRequest, Order
from .serializers import OrderSerializer, PaymentStatusSerializer, DocumentEmailSerializer
from apps.categories.files import BROKEN_FILE
from .utils import (admin_document_url, file_problem, notify_admin_in_background, report_stuck_requests_in_background,
                    send_document_to_email)


# One address gets the first letter and two repeats within ten minutes; one visitor gets
# a handful of documents an hour. Anything beyond that is someone using the form to send mail.
EMAIL_LIMIT = (3, timedelta(minutes=10))
IP_LIMIT = (20, timedelta(hours=1))
TOO_MANY = 'Слишком много запросов. Попробуйте через 10 минут или напишите нам на info@pravo-dok.ru.'


UNAVAILABLE = 'Документ временно недоступен. Напишите нам на info@pravo-dok.ru — пришлём его вручную.'


def refuse_broken_document(document, email, ip):
  """Answer for a document whose file cannot be opened: no letter, an entry in the journal, a note to the admin."""
  problem = file_problem(document.file)
  if not problem:
    return None
  # One note a day per document is enough; every refused visitor stays in the journal with their address.
  reported = DocumentRequest.objects.filter(
    document=document, status=DocumentRequest.FAILED, error__startswith=BROKEN_FILE,
    created_at__gte=timezone.now() - timedelta(days=1)).exists()
  DocumentRequest.objects.create(
    email=email, document=document, document_title=document.title, ip=ip,
    status=DocumentRequest.FAILED, error=f'{BROKEN_FILE}: {problem}')
  if not reported:
    notify_admin_in_background(
      f'Посетитель {email} не получил документ «{document.title}»: файл повреждён ({problem}).\n'
      f'Загрузите исправный файл: {admin_document_url(document)}\n'
      'Потом отправьте письмо ещё раз из журнала отправок: там записаны все, кто не получил этот документ.')
  return Response({'message': UNAVAILABLE}, status=status.HTTP_409_CONFLICT)


def client_ip(request):
  # nginx puts the visitor's address here; the API port itself is not reachable from outside.
  value = request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR')
  try:
    return str(ipaddress.ip_address(value))
  except ValueError:
    return None


def over_limit(email, ip):
  now = timezone.now()
  count, period = EMAIL_LIMIT
  if DocumentRequest.objects.filter(email=email, created_at__gte=now - period).count() >= count:
    return True
  count, period = IP_LIMIT
  return bool(ip) and DocumentRequest.objects.filter(ip=ip, created_at__gte=now - period).count() >= count



class CreateNewOrderView(generics.CreateAPIView):
  queryset = Order.objects.all()
  serializer_class = OrderSerializer

  def create(self, request, *args, **kwargs):
    if not settings.PAYMENTS_ENABLED:
      serializer = DocumentEmailSerializer(data=request.data)
      serializer.is_valid(raise_exception=True)
      document = serializer.validated_data['description']
      email = serializer.validated_data['user_email'].strip().lower()
      ip = client_ip(request)
      report_stuck_requests_in_background()
      if over_limit(email, ip):
        return Response({'message': TOO_MANY}, status=status.HTTP_429_TOO_MANY_REQUESTS)
      refusal = refuse_broken_document(document, email, ip)
      if refusal:
        return refusal
      entry = DocumentRequest.objects.create(email=email, document=document, document_title=document.title, ip=ip)
      try:
        send_document_to_email.delay(request_id=entry.pk)
      except Exception as e:
        logger.exception('Не удалось поставить отправку документа в очередь')
        entry.status = DocumentRequest.FAILED
        entry.error = f'Очередь недоступна: {e}'
        entry.save(update_fields=['status', 'error'])
        return Response({'message': 'Не удалось отправить запрос. Попробуйте ещё раз.'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)
      return Response({'message': f'Письмо с документом отправлено на {email}. Обычно оно приходит в течение минуты.'},
                      status=status.HTTP_202_ACCEPTED)
    serializer = self.get_serializer(data=request.data)
    if not serializer.is_valid():
      return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    # Before the payment is created: a client must not pay for a file that cannot be opened.
    description = str(serializer.validated_data.get('description') or '')
    document = Documents.objects.filter(pk=description).first() if description.isdigit() else None
    if document:
      refusal = refuse_broken_document(document, serializer.validated_data.get('user_email') or '', client_ip(request))
      if refusal:
        return refusal
    order = serializer.save()
    return Response({
        'order_id': order[0].order_id,
        'confirmation_token': order[1],
        'message': 'Order created successfully',
      }, status=status.HTTP_201_CREATED)



class PaymentStatusView(generics.CreateAPIView):
  queryset = Order.objects.all()
  serializer_class = PaymentStatusSerializer

  def post(self, request, *args, **kwargs):
    serializer = self.serializer_class(data=request.data)
    if serializer.is_valid():
      payment_data = serializer.validated_data['object']
      payment_id = payment_data.get('id')
      payment_status = payment_data.get('status')
      if payment_status == 'succeeded':
        try:
          order = Order.objects.get(order_id=payment_id)
          order.is_paid = True
          document = Documents.objects.filter(pk=order.description).first() if str(order.description).isdigit() else None
          entry = DocumentRequest.objects.create(
            email=order.user_email, document=document, paid=True,
            document_title=document.title if document else f'Документ с id {order.description}')
          send_document_to_email.delay(request_id=entry.pk)
          order.is_completed = True
          order.save()
          logger.info(f'Документы отправлены, заказ {payment_id} исполнен')
          return Response(
            {'message': 'Payment succeeded'},
            status=status.HTTP_200_OK
          )
        except Exception as e:
          logger.error(f'При обработке ответа от юкассы данных платежа произошла ошибка: {e}', exc_info=True)
          return Response(
              {'error': 'Order processing failed'},
              status=status.HTTP_403_FORBIDDEN
          )
      else:
        logger.info(f'Статус платежа {payment_id} не succeeded')
        return Response(
          {'message': 'Payment not succeeded'},
          status=status.HTTP_403_FORBIDDEN
        )
    else:
      logger.error('Данные от юкассы не получилось сериализовать')
      return Response({'error': 'Payment data not provided'}, status=status.HTTP_400_BAD_REQUEST)



class PaymentConfigView(APIView):
  def get(self, request):
    response = Response({'payments_enabled': settings.PAYMENTS_ENABLED})
    response['Cache-Control'] = 'no-store'
    return response
