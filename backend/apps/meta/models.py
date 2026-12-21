import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.db import models

class MetaTags(models.Model):
  slug = models.CharField(
    max_length=255,
    help_text='Путь страгицы (без начального "/", например: about, categories/слаг категории)',
    verbose_name='Путь'
  )
  title = models.CharField(max_length=255, verbose_name='Title')
  description = models.TextField(verbose_name='Description', blank=True)
  keywords = models.CharField(max_length=255, blank=True, verbose_name='Keywords')

  class Meta:
    verbose_name = 'Мета Тег'
    verbose_name_plural = 'Мета Теги'

  def __str__(self):
    return self.title


# The counter the site used before this setting existed.
DEFAULT_METRIKA_ID = '102650009'


def extract_metrika_id(value: str) -> str:
  """Accepts the counter number or the whole Metrika snippet and returns the number."""
  value = value.strip()
  if not value or value.isdigit():
    return value
  match = re.search(r'ym\(\s*(\d+)', value) or re.search(r'mc\.yandex\.ru/watch/(\d+)', value)
  if not match:
    raise ValidationError('Укажите номер счётчика (только цифры) или вставьте код Метрики целиком.')
  return match.group(1)


def extract_verification_code(value: str) -> str:
  """Accepts the code or the whole <meta ... content="..."> tag and returns the code."""
  value = value.strip()
  match = re.search(r'content\s*=\s*["\']([^"\']+)["\']', value)
  if match:
    value = match.group(1).strip()
  if value and not re.fullmatch(r'[A-Za-z0-9_-]+', value):
    raise ValidationError('Код может содержать только латинские буквы, цифры, «-» и «_».')
  return value


class SiteSettings(models.Model):
  """Settings that apply to every page of the site. There is only one record."""

  metrika_id = models.CharField(
    'Яндекс Метрика: номер счётчика',
    # Long enough for a pasted snippet; only the number is stored.
    max_length=2000, blank=True, default=DEFAULT_METRIKA_ID,
    help_text='Номер счётчика, например 102650009. Можно вставить код Метрики целиком — номер извлечётся сам. '
              'Пусто — счётчик на сайте не выводится.',
  )
  yandex_verification = models.CharField(
    'Яндекс.Вебмастер: код подтверждения',
    max_length=500, blank=True,
    help_text='Значение content из мета-тега yandex-verification. Можно вставить мета-тег целиком.',
  )
  google_verification = models.CharField(
    'Google Search Console: код подтверждения',
    max_length=500, blank=True,
    help_text='Значение content из мета-тега google-site-verification. Можно вставить мета-тег целиком.',
  )

  class Meta:
    verbose_name = 'Настройки сайта'
    verbose_name_plural = 'Настройки сайта'

  def __str__(self):
    return 'Настройки сайта'

  def clean(self):
    errors = {}
    for field, extract in (('metrika_id', extract_metrika_id),
                           ('yandex_verification', extract_verification_code),
                           ('google_verification', extract_verification_code)):
      try:
        setattr(self, field, extract(getattr(self, field)))
      except ValidationError as error:
        errors[field] = error.messages
    if errors:
      raise ValidationError(errors)

  def save(self, *args, **kwargs):
    self.pk = 1
    # Creating the record a second time updates the existing one.
    kwargs['force_insert'] = False
    super().save(*args, **kwargs)

  @classmethod
  def load(cls):
    """The saved record, or the defaults while nothing has been saved yet."""
    return cls.objects.filter(pk=1).first() or cls(pk=1)


def normalize_path(value: str) -> str:
  """A path from the site's root: a pasted full address loses its domain, the trailing slash goes."""
  value = urlsplit(value.strip()).path or '/'
  value = '/' + value.lstrip('/')
  return value.rstrip('/') or '/'


class Redirect(models.Model):
  """A permanent (301) move of a page. Changing a category's address in the admin adds one by itself."""

  old_path = models.CharField(
    'Старый адрес', max_length=500, unique=True,
    help_text='Путь от корня сайта, например /categories/semejnoe-pravo/brachnyj-dogovor/staryj-slug')
  new_path = models.CharField('Новый адрес', max_length=500, help_text='Куда вести, например /categories/semejnoe-pravo')
  auto = models.BooleanField('Создан автоматически', default=False, editable=False)
  created_at = models.DateTimeField('Создан', auto_now_add=True)

  class Meta:
    verbose_name = 'Редирект'
    verbose_name_plural = 'Редиректы (301)'
    ordering = ['-created_at']

  def __str__(self):
    return f'{self.old_path} → {self.new_path}'

  def clean(self):
    self.old_path = normalize_path(self.old_path)
    self.new_path = normalize_path(self.new_path)
    if self.old_path == self.new_path:
      raise ValidationError('Старый и новый адреса совпадают.')
    if Redirect.objects.filter(old_path=self.new_path).exclude(pk=self.pk).exists():
      raise ValidationError({'new_path': 'С этого адреса уже есть редирект: укажите конечный адрес.'})

  def save(self, *args, **kwargs):
    self.old_path = normalize_path(self.old_path)
    self.new_path = normalize_path(self.new_path)
    super().save(*args, **kwargs)
    # Earlier moves lead straight to the new address, without a chain of redirects.
    Redirect.objects.filter(new_path=self.old_path).exclude(pk=self.pk).update(new_path=self.new_path)

  @classmethod
  def record(cls, old_path: str, new_path: str):
    """Called when a page moves. A page that comes back to an old address is no longer redirected from it."""
    if old_path == new_path:
      return
    cls.objects.filter(old_path=new_path).delete()
    redirect = cls.objects.filter(old_path=old_path).first() or cls(old_path=old_path)
    redirect.new_path = new_path
    redirect.auto = True
    redirect.save()
