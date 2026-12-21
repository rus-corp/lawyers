from django.core.management.base import BaseCommand

from apps.categories.models import Documents
from apps.categories.previews import make_preview, unused_previews


class Command(BaseCommand):
  help = 'Делает картинки первых страниц документов. По умолчанию только тем, у кого картинки ещё нет.'

  def add_arguments(self, parser):
    parser.add_argument('--all', action='store_true', help='Пересоздать картинки всем документам')
    parser.add_argument('--clean', action='store_true',
                        help='Только удалить из папки previews картинки, на которые не ссылается ни один документ. '
                             'Запускать, когда документы никто не загружает.')

  def handle(self, *args, **options):
    if options['clean']:
      unused = unused_previews(Documents.objects.all())
      storage = Documents._meta.get_field('preview_image').storage
      for name in unused:
        storage.delete(name)
      self.stdout.write(self.style.SUCCESS(f'Удалено лишних картинок: {len(unused)}'))
      return
    documents = Documents.objects.exclude(file='').order_by('pk')
    if not options['all']:
      documents = documents.filter(preview_image='')
    total = documents.count()
    failed = 0
    for number, document in enumerate(documents.iterator(), start=1):
      try:
        make_preview(document)
        self.stdout.write(f'{number}/{total} {document.title}')
      except Exception as e:
        failed += 1
        self.stderr.write(f'{number}/{total} {document.title}: {e}')
    self.stdout.write(self.style.SUCCESS(f'Готово: {total - failed} из {total}'))
