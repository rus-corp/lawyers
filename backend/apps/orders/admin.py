from django.contrib import admin, messages

from .models import DocumentRequest, Order
from .utils import send_document_to_email

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
  list_display = ('order_id', 'user_email', 'price', 'created_at', 'is_paid', 'is_completed', 'is_canceled')
  search_fields = ('order_id', 'user_email')
  list_filter = ('is_paid', 'is_completed', 'is_canceled')
  ordering = ('-created_at',)
  readonly_fields = ('created_at', 'updated_at')


@admin.register(DocumentRequest)
class DocumentRequestAdmin(admin.ModelAdmin):
  """Read-only: the entries are written by the site and the mail task."""

  list_display = ('created_at', 'email', 'document_title', 'status', 'sent_at', 'attempts', 'paid', 'ip')
  list_display_links = ('created_at', 'email')
  list_filter = ('status', 'paid', 'created_at')
  search_fields = ('email', 'document_title', 'ip')
  date_hierarchy = 'created_at'
  fields = ('created_at', 'email', 'document', 'document_title', 'status', 'sent_at', 'attempts', 'error', 'paid', 'ip')
  readonly_fields = fields
  actions = ('send_again',)

  def has_add_permission(self, request):
    return False

  def has_change_permission(self, request, obj=None):
    return False

  @admin.action(description='Отправить письмо ещё раз', permissions=['view'])
  def send_again(self, request, queryset):
    sent = 0
    for entry in queryset.exclude(document=None):
      repeat = DocumentRequest.objects.create(
        email=entry.email, document=entry.document, document_title=entry.document.title, paid=entry.paid)
      try:
        send_document_to_email.delay(request_id=repeat.pk)
      except Exception as e:
        repeat.status = DocumentRequest.FAILED
        repeat.error = f'Очередь недоступна: {e}'
        repeat.save(update_fields=['status', 'error'])
        self.message_user(request, f'Очередь недоступна: {e}', messages.ERROR)
        return
      sent += 1
    skipped = queryset.count() - sent
    self.message_user(request, f'Поставлено в очередь писем: {sent}.' + (f' Пропущено без документа: {skipped}.' if skipped else ''))
