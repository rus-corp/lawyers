from django.db import models


class Order(models.Model):
  order_id = models.CharField(max_length=255, unique=True, verbose_name='ID заказа',)
  user_email = models.EmailField(verbose_name='Email пользователя', null=True, blank=True)
  description = models.CharField(max_length=155, verbose_name='Номер документа', null=True, blank=True)
  price = models.IntegerField(verbose_name='Цена')
  created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
  updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата обновления')
  is_paid = models.BooleanField(default=False, verbose_name='Оплачен', null=True, blank=True)
  is_completed = models.BooleanField(default=False, verbose_name='Завершен', null=True, blank=True)
  is_canceled = models.BooleanField(default=False, verbose_name='Отменен', null=True, blank=True)

  class Meta:
    verbose_name = 'Заказ'
    verbose_name_plural = 'Заказы'
    ordering = ['-created_at']
  
  def __str__(self):
    return self.order_id


class DocumentRequest(models.Model):
  """One letter with a document: who asked for which document and what became of the letter."""

  QUEUED = 'queued'
  SENT = 'sent'
  FAILED = 'failed'
  STATUSES = [
    (QUEUED, 'В очереди'),
    (SENT, 'Отправлено'),
    (FAILED, 'Ошибка'),
  ]

  email = models.EmailField('Email')
  document = models.ForeignKey(
    'categories.Documents', on_delete=models.SET_NULL, null=True, blank=True,
    related_name='requests', verbose_name='Документ')
  # Kept as it was at the time of the request, so the entry stays readable if the document is renamed or removed.
  document_title = models.CharField('Название документа', max_length=255)
  ip = models.GenericIPAddressField('IP', null=True, blank=True)
  paid = models.BooleanField('После оплаты', default=False)
  status = models.CharField('Статус', max_length=10, choices=STATUSES, default=QUEUED)
  attempts = models.PositiveSmallIntegerField('Попыток', default=0)
  error = models.TextField('Ошибка', blank=True)
  created_at = models.DateTimeField('Запрошено', auto_now_add=True, db_index=True)
  sent_at = models.DateTimeField('Отправлено', null=True, blank=True)
  # Set once the administrator has been told that the letter is stuck in the queue.
  stuck_reported = models.BooleanField(default=False, editable=False)

  class Meta:
    verbose_name = 'Отправка документа'
    verbose_name_plural = 'Журнал отправок'
    ordering = ['-created_at']
    indexes = [
      models.Index(fields=['email', 'created_at']),
      models.Index(fields=['ip', 'created_at']),
      models.Index(fields=['status', 'created_at']),
    ]

  def __str__(self):
    return f'{self.email}: {self.document_title}'
