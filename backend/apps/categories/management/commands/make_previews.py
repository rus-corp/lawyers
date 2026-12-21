from django.core.management.base import BaseCommand

from apps.categories.models import Documents
from apps.categories.previews import make_preview


class Command(BaseCommand):
  help = 'Делает картинки первых страниц документов. По умолчанию только тем, у кого картинки ещё нет.'

  def add_arguments(self, parser):
    parser.add_argument('--all', action='store_true', help='Пересоздать картинки всем документам')

  def handle(self, *args, **options):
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
