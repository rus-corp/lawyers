import os
import subprocess
import tempfile
from datetime import date
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image, ImageDraw
from rest_framework.test import APIClient
from apps.meta.models import MetaTags, Redirect
from .forms import DocumentForm
from .models import Category, DocumentContent, DocumentFAQ, Documents, Instructions, Lawyer, PopularDocument, Tag
from .files import docx_problem
from .previews import PreviewError, encode_webp, make_preview, render_first_page
from .sample_files import damaged_docx_bytes, docx_bytes
from .tasks import make_document_preview


class CategoryURLTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    self.root = Category.objects.create(title='Семейное право', slug='family')
    self.parent = Category.objects.create(title='Алименты', slug='alimony', parent=self.root)
    self.leaf = Category.objects.create(title='Иск', slug='claim', parent=self.parent)
    self.document = Documents.objects.create(title='Документ', slug='different-document-slug', category=self.leaf)
    self.url = '/categories/family/alimony/claim'

  def test_document_url_uses_complete_category_path(self):
    response = self.client.get('/api/categories/path/family/alimony/claim/')
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.data['document']['id'], self.document.pk)
    self.assertEqual(response.data['document']['url'], self.url)
    self.assertEqual([item['url'] for item in response.data['category']['breadcrumbs']],
      ['/categories/family', '/categories/family/alimony', self.url])

  def test_wrong_ancestry_or_missing_document_returns_404(self):
    for path in ['wrong/alimony/claim', 'family/wrong/claim', 'claim', 'missing']:
      self.assertEqual(self.client.get(f'/api/categories/path/{path}/').status_code, 404)
    self.document.delete()
    self.assertEqual(self.client.get('/api/categories/path/family/alimony/claim/').status_code, 404)

  def test_legacy_lookup_provides_redirect_target(self):
    response = self.client.get('/api/categories/documents/claim/')
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.data['url'], self.url)
    self.assertEqual(self.client.get('/api/categories/documents/missing/').status_code, 404)

  def test_catalog_and_search_use_same_urls(self):
    children = self.client.get('/api/categories/alimony/').data
    self.assertEqual(children[0]['url'], self.url)
    search = self.client.get('/api/categories/search/claim/').data
    self.assertEqual(search[-1]['url'], self.url)
    self.assertEqual(self.client.get('/api/categories/search/missing/').status_code, 404)

  def test_category_pages_resolve_without_document(self):
    response = self.client.get('/api/categories/path/family/alimony/')
    self.assertEqual(response.status_code, 200)
    self.assertIsNone(response.data['document'])

  def test_sitemap_uses_only_canonical_existing_paths(self):
    Category.objects.create(title='Empty', slug='empty', parent=self.parent)
    urls = [item['url'] for item in self.client.get('/api/categories/sitemap/').data]
    self.assertEqual(urls, ['/categories/family', '/categories/family/alimony', self.url])

  def test_sitemap_dates_follow_the_latest_change_below(self):
    other = Category.objects.create(title='Раздел имущества', slug='property', parent=self.root)
    before = {item['url']: item['lastmod'] for item in self.client.get('/api/categories/sitemap/').data}
    self.document.title = 'Документ, новая редакция'
    self.document.save()
    after = {item['url']: item['lastmod'] for item in self.client.get('/api/categories/sitemap/').data}
    for url in ('/categories/family', '/categories/family/alimony', self.url):
      self.assertGreater(after[url], before[url])
      self.assertEqual(after[url], self.document.updated_at.isoformat())
    self.assertEqual(after[other.get_url()], before[other.get_url()])
    with self.assertNumQueries(2):
      self.client.get('/api/categories/sitemap/')

  def test_nested_metadata_key_resolves(self):
    MetaTags.objects.create(slug=self.url.lstrip('/'), title='SEO title')
    response = self.client.get('/api/meta/categories/family/alimony/claim/')
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.data['title'], 'SEO title')



class CategoryDocumentsTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    self.root = Category.objects.create(title='Семейное право', slug='family', description='Документы для семейных споров')
    self.alimony = Category.objects.create(title='Алименты', slug='alimony', parent=self.root)
    self.divorce = Category.objects.create(title='Расторжение брака', slug='divorce', parent=self.root)
    self.claim = Category.objects.create(title='Иск', slug='claim', parent=self.alimony)
    self.petition = Category.objects.create(title='Заявление', slug='petition', parent=self.divorce)
    Category.objects.create(title='Без документа', slug='empty', parent=self.divorce)
    labour = Category.objects.create(title='Трудовое право', slug='labour')
    firing = Category.objects.create(title='Увольнение', slug='firing', parent=labour)
    resignation = Category.objects.create(title='Заявление об увольнении', slug='resignation', parent=firing)

    self.detailed = Documents.objects.create(
      title='Иск о взыскании алиментов', slug='claim-document', category=self.claim, price=590,
      description='Для взыскания алиментов на ребёнка', pages=4)
    self.detailed.tags.add(
      Tag.objects.create(title='дети', slug='children'),
      Tag.objects.create(title='алименты', slug='alimony'))
    self.plain = Documents.objects.create(title='Заявление о расторжении брака', slug='petition-document', category=self.petition)
    Documents.objects.create(title='Заявление об увольнении', slug='resignation-document', category=resignation)
    # Attached to a subsection instead of a third-level category: it has no page, so it is not listed.
    Documents.objects.create(title='Не на своём месте', slug='misplaced-document', category=self.divorce)

  def test_category_lists_all_its_documents_with_details(self):
    response = self.client.get('/api/categories/family/documents/')
    self.assertEqual(response.status_code, 200)
    self.assertEqual([item['id'] for item in response.data], [self.detailed.pk, self.plain.pk])
    self.assertEqual(response.data[0], {
      'id': self.detailed.pk,
      'title': 'Иск о взыскании алиментов',
      'slug': 'claim-document',
      'price': 590,
      'url': '/categories/family/alimony/claim',
      'description': 'Для взыскания алиментов на ребёнка',
      'pages': 4,
      'tags': ['алименты', 'дети'],
      'section': {'title': 'Алименты', 'url': '/categories/family/alimony'},
    })

  def test_document_without_details_has_empty_values(self):
    item = self.client.get('/api/categories/family/documents/').data[1]
    self.assertEqual((item['description'], item['pages'], item['tags']), ('', None, []))
    self.assertEqual(item['section'], {'title': 'Расторжение брака', 'url': '/categories/family/divorce'})

  def test_subsection_and_document_category_return_their_own_documents(self):
    for slug in ('alimony', 'claim'):
      data = self.client.get(f'/api/categories/{slug}/documents/').data
      self.assertEqual([item['url'] for item in data], ['/categories/family/alimony/claim'])
      self.assertEqual(data[0]['section'], {'title': 'Алименты', 'url': '/categories/family/alimony'})
    self.assertEqual(self.client.get('/api/categories/empty/documents/').data, [])

  def test_unknown_category_returns_404(self):
    self.assertEqual(self.client.get('/api/categories/missing/documents/').status_code, 404)

  def test_number_of_queries_does_not_depend_on_number_of_documents(self):
    for index in range(5):
      leaf = Category.objects.create(title=f'Иск {index}', slug=f'claim-{index}', parent=self.alimony)
      Documents.objects.create(title=f'Документ {index}', slug=f'document-{index}', category=leaf)
    # category, descendants, documents, tags
    with self.assertNumQueries(4):
      response = self.client.get('/api/categories/family/documents/')
    self.assertEqual(len(response.data), 7)
    # a nested category adds one query for its ancestors
    with self.assertNumQueries(5):
      response = self.client.get('/api/categories/alimony/documents/')
    self.assertEqual(len(response.data), 6)

  def test_existing_endpoints_carry_new_fields(self):
    data = self.client.get('/api/categories/path/family/alimony/claim/').data
    self.assertEqual(data['document']['description'], 'Для взыскания алиментов на ребёнка')
    self.assertEqual(data['document']['pages'], 4)
    self.assertEqual(data['document']['tags'], ['алименты', 'дети'])
    categories = self.client.get('/api/categories/').data
    self.assertEqual(categories[0]['description'], 'Документы для семейных споров')

  def test_title_search_works_on_a_fresh_database(self):
    response = self.client.get('/api/categories/', {'title': 'Алименты'})
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.data[0]['title'], 'Алименты')


class DocumentFormTests(TestCase):
  def setUp(self):
    root = Category.objects.create(title='Семейное право', slug='family')
    parent = Category.objects.create(title='Алименты', slug='alimony', parent=root)
    self.taken = Category.objects.create(title='Иск', slug='claim', parent=parent)
    self.free = Category.objects.create(title='Заявление', slug='petition', parent=parent)
    self.document = Documents.objects.create(title='Иск', slug='claim-document', category=self.taken, file='claim.docx')

  def test_new_document_is_offered_only_free_categories(self):
    self.assertEqual(list(DocumentForm().fields['category'].queryset), [self.free])

  def test_existing_document_can_be_saved_in_its_own_category(self):
    tag = Tag.objects.create(title='алименты', slug='alimony')
    form = DocumentForm(instance=self.document, data={
      'title': 'Иск', 'slug': 'claim-document', 'category': self.taken.pk, 'price': 0,
      'description': 'Кратко', 'pages': 3, 'tags': [tag.pk],
    })
    self.assertTrue(form.is_valid(), form.errors)
    document = form.save()
    self.assertEqual((document.description, document.pages, list(document.tags.all())), ('Кратко', 3, [tag]))


class AdminPagesTests(TestCase):
  def setUp(self):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    root = Category.objects.create(title='Семейное право', slug='family')
    parent = Category.objects.create(title='Алименты', slug='alimony', parent=root)
    self.leaf = Category.objects.create(title='Иск', slug='claim', parent=parent)
    self.document = Documents.objects.create(title='Иск', slug='claim-document', category=self.leaf, file='claim.docx')

  def test_document_form_offers_new_fields_and_current_category(self):
    response = self.client.get(f'/admin/categories/documents/{self.document.pk}/change/')
    self.assertEqual(response.status_code, 200)
    for field in ('description', 'pages', 'tags'):
      self.assertContains(response, f'name="{field}"')
    self.assertContains(response, f'<option value="{self.leaf.pk}" selected>')

  def test_category_and_tag_pages_open(self):
    self.assertContains(self.client.get(f'/admin/categories/category/{self.leaf.pk}/change/'), 'name="description"')
    self.assertEqual(self.client.get('/admin/categories/tag/add/').status_code, 200)
    self.assertEqual(self.client.get('/admin/categories/documents/').status_code, 200)


class DocumentPageContentTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    root = Category.objects.create(title='Семейное право', slug='family')
    parent = Category.objects.create(title='Брак', slug='marriage', parent=root)
    self.leaf = Category.objects.create(title='Иск о расторжении брака', slug='claim', parent=parent)
    self.document = Documents.objects.create(title='Иск о расторжении брака', slug='divorce', category=self.leaf, file='divorce.docx')
    self.path = '/api/categories/path/family/marriage/claim/'

  def test_document_without_content(self):
    data = self.client.get(self.path).data['document']
    self.assertIsNone(data['content'])
    self.assertEqual(data['faq'], [])

  def test_content_questions_and_lawyer_are_returned(self):
    lawyer = Lawyer.objects.create(name='Иванова Анна', slug='ivanova', position='Юрист по семейным спорам')
    DocumentContent.objects.create(
      document=self.document, lead='Вступление', when_needed='- Супруг против развода\n- Есть общие дети',
      reviewed_by=lawyer, reviewed_at=date(2026, 11, 1))
    DocumentFAQ.objects.create(document=self.document, question='Второй вопрос?', answer='Да', order=2)
    DocumentFAQ.objects.create(document=self.document, question='Первый вопрос?', answer='Нет', order=1)
    data = self.client.get(self.path).data['document']
    self.assertEqual(data['content']['lead'], 'Вступление')
    self.assertEqual(data['content']['when_needed'], '- Супруг против развода\n- Есть общие дети')
    self.assertEqual(data['content']['reviewed_by']['name'], 'Иванова Анна')
    self.assertEqual(data['content']['reviewed_at'], '2026-11-01')
    self.assertEqual(data['faq'], [{'question': 'Первый вопрос?', 'answer': 'Нет'}, {'question': 'Второй вопрос?', 'answer': 'Да'}])

  def test_content_changes_move_the_sitemap_date(self):
    stamp = lambda: Documents.objects.get(pk=self.document.pk).updated_at
    before = stamp()
    content = DocumentContent.objects.create(document=self.document, lead='Текст')
    after_content = stamp()
    self.assertGreater(after_content, before)
    question = DocumentFAQ.objects.create(document=self.document, question='Вопрос?', answer='Ответ')
    after_question = stamp()
    self.assertGreater(after_question, after_content)
    question.delete()
    self.assertGreater(stamp(), after_question)
    lastmod = {item['url']: item['lastmod'] for item in self.client.get('/api/categories/sitemap/').data}
    self.assertEqual(lastmod['/categories/family/marriage/claim'], stamp().isoformat())
    content.delete()

  def test_admin_saves_content_and_questions_with_the_document(self):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    url = f'/admin/categories/documents/{self.document.pk}/change/'
    page = self.client.get(url)
    for field in ('content-0-lead', 'content-0-filing', 'content-0-reviewed_by', 'faq-0-question'):
      self.assertContains(page, f'name="{field}"')
    data = {
      'title': self.document.title, 'slug': self.document.slug, 'category': self.leaf.pk, 'price': 0,
      'description': '', 'pages': '',
      'content-TOTAL_FORMS': 1, 'content-INITIAL_FORMS': 0, 'content-MIN_NUM_FORMS': 0, 'content-MAX_NUM_FORMS': 1,
      'content-0-id': '', 'content-0-document': self.document.pk,
      'content-0-lead': 'Вступление из админки', 'content-0-filing': '- В районный суд',
      'faq-TOTAL_FORMS': 1, 'faq-INITIAL_FORMS': 0, 'faq-MIN_NUM_FORMS': 0, 'faq-MAX_NUM_FORMS': 1000,
      'faq-0-id': '', 'faq-0-document': self.document.pk,
      'faq-0-question': 'Сколько длится рассмотрение?', 'faq-0-answer': 'Обычно около месяца', 'faq-0-order': 0,
    }
    for name in ('seo_title', 'seo_description', 'h1', 'when_needed', 'whats_inside', 'legal_basis',
                 'attachments', 'preview', 'reviewed_by', 'reviewed_at'):
      data[f'content-0-{name}'] = ''
    response = self.client.post(url, data)
    self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and response.context.get('errors'))
    self.document.refresh_from_db()
    self.assertEqual(self.document.content.lead, 'Вступление из админки')
    self.assertEqual(list(self.document.faq.values_list('question', flat=True)), ['Сколько длится рассмотрение?'])



class RelatedDocumentsTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    self.root = Category.objects.create(title='Семья', slug='family')
    self.group = Category.objects.create(title='Алименты', slug='alimony', parent=self.root)
    self.other_group = Category.objects.create(title='Развод', slug='divorce', parent=self.root)
    self.documents = []
    for letter in 'abcde':
      leaf = Category.objects.create(title=f'Иск {letter}', slug=f'claim-{letter}', parent=self.group)
      self.documents.append(Documents.objects.create(title=f'Иск {letter}', slug=f'doc-{letter}', category=leaf))
    leaf = Category.objects.create(title='Иск о разводе', slug='divorce-claim', parent=self.other_group)
    self.divorce = Documents.objects.create(title='Иск о разводе', slug='divorce-doc', category=leaf)

  def related(self, path):
    return self.client.get(f'/api/categories/path/{path}/').data['related']

  def test_neighbours_follow_the_document_and_wrap_around(self):
    self.assertEqual([item['title'] for item in self.related('family/alimony/claim-c')], ['Иск d', 'Иск e', 'Иск a', 'Иск b'])
    self.assertEqual(self.related('family/alimony/claim-c')[0]['url'], '/categories/family/alimony/claim-d')

  def test_small_group_is_filled_from_the_section(self):
    related = self.related('family/divorce/divorce-claim')
    self.assertEqual(len(related), 4)
    self.assertEqual(related[0]['url'], '/categories/family/alimony/claim-a')

  def test_document_page_reports_preview_and_instructions(self):
    data = self.client.get('/api/categories/path/family/alimony/claim-a/').data['document']
    self.assertIsNone(data['preview'])
    self.assertFalse(data['has_instructions'])
    Instructions.objects.create(title='Как заполнить', category=self.root, file='instructions/howto.docx')
    Documents.objects.filter(pk=self.documents[0].pk).update(preview_image='previews/doc-a.webp', preview_width=800, preview_height=1131)
    data = self.client.get('/api/categories/path/family/alimony/claim-a/').data['document']
    self.assertEqual(data['preview'], {'url': '/media/previews/doc-a.webp', 'width': 800, 'height': 1131})
    self.assertTrue(data['has_instructions'])


class PreviewTests(TestCase):
  def setUp(self):
    self.media = tempfile.TemporaryDirectory()
    self.addCleanup(self.media.cleanup)
    media = override_settings(MEDIA_ROOT=self.media.name)
    media.enable()
    self.addCleanup(media.disable)
    self.leaf = Category.objects.create(title='Лист', slug='leaf')
    self.document = Documents.objects.create(
      title='Документ', slug='doc', category=self.leaf, file=SimpleUploadedFile('doc.docx', docx_bytes()))

  def page(self):
    # A sheet of text: noise compresses badly, like real lines of type.
    image = Image.effect_noise((1240, 1754), 40).convert('RGB')
    ImageDraw.Draw(image).rectangle((100, 100, 1140, 300), fill='white')
    return image

  def test_picture_is_webp_within_the_size_limit(self):
    data, width, height = encode_webp(self.page())
    self.assertLessEqual(len(data), 100 * 1024)
    self.assertLessEqual(width, 800)
    with Image.open(BytesIO(data)) as picture:
      self.assertEqual((picture.format, picture.size), ('WEBP', (width, height)))

  def test_preview_is_saved_without_touching_the_sitemap_date(self):
    changed = Documents.objects.get(pk=self.document.pk).updated_at
    with patch('apps.categories.previews.render_first_page', return_value=self.page()):
      make_preview(self.document)
      first = Documents.objects.get(pk=self.document.pk)
      make_preview(first)
    document = Documents.objects.get(pk=self.document.pk)
    self.assertTrue(document.preview_image.name.startswith(f'previews/{document.pk}'))
    with Image.open(document.preview_image.path) as picture:
      self.assertEqual(picture.size, (document.preview_width, document.preview_height))
    self.assertEqual(document.updated_at, changed)
    # The picture made first was replaced, not left behind.
    self.assertEqual(os.listdir(os.path.join(self.media.name, 'previews')), [os.path.basename(document.preview_image.name)])

  @patch('apps.categories.previews.subprocess.run')
  def test_unreadable_file_is_named_in_the_error(self, run):
    # LibreOffice exits with 0 and writes no PDF when it cannot read the file.
    run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout='', stderr='Error: source file could not be loaded')
    with self.assertRaisesMessage(PreviewError, 'LibreOffice не сделал PDF из файла doc.docx'):
      render_first_page(self.document.file.path)
    # One more try before giving up; pdftoppm is not started without a PDF.
    self.assertEqual(run.call_count, 2)

  def test_documents_without_preview_can_be_listed(self):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    page = self.client.get('/admin/categories/documents/?preview=no')
    self.assertContains(page, 'Документ')

  def test_long_slug_fits_and_leftovers_are_cleaned(self):
    Documents.objects.filter(pk=self.document.pk).update(slug='s' * 200)
    document = Documents.objects.get(pk=self.document.pk)
    with patch('apps.categories.previews.render_first_page', return_value=self.page()):
      make_preview(document)
    document.refresh_from_db()
    self.assertEqual(document.preview_image.name, f'previews/{document.pk}.webp')
    stray = os.path.join(self.media.name, 'previews', 'left-by-a-failed-run.webp')
    with open(stray, 'wb') as f:
      f.write(b'webp')
    call_command('make_previews', clean=True, stdout=StringIO())
    self.assertEqual(os.listdir(os.path.join(self.media.name, 'previews')), [f'{document.pk}.webp'])

  def test_picture_is_removed_when_it_cannot_be_recorded(self):
    with patch('apps.categories.previews.render_first_page', return_value=self.page()), \
         patch('django.db.models.query.QuerySet.update', side_effect=RuntimeError('value too long')):
      with self.assertRaises(RuntimeError):
        make_preview(self.document)
    self.assertEqual(os.listdir(os.path.join(self.media.name, 'previews')), [])

  def test_failed_conversion_is_logged(self):
    with patch('apps.categories.tasks.make_preview', side_effect=RuntimeError('soffice not found')):
      with self.assertLogs('django', level='ERROR') as logs:
        make_document_preview(self.document.pk)
    self.assertIn('soffice not found', logs.output[0])

  @patch('apps.categories.tasks.make_document_preview.delay')
  def test_upload_in_admin_queues_a_preview(self, delay):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    data = {
      'title': 'Документ', 'slug': 'doc', 'category': self.leaf.pk, 'price': 0, 'description': '', 'pages': '',
      'file': SimpleUploadedFile('new.docx', docx_bytes('Новая версия')),
      'content-TOTAL_FORMS': 0, 'content-INITIAL_FORMS': 0, 'content-MIN_NUM_FORMS': 0, 'content-MAX_NUM_FORMS': 1,
      'faq-TOTAL_FORMS': 0, 'faq-INITIAL_FORMS': 0, 'faq-MIN_NUM_FORMS': 0, 'faq-MAX_NUM_FORMS': 1000,
    }
    with self.captureOnCommitCallbacks(execute=True):
      response = self.client.post(f'/admin/categories/documents/{self.document.pk}/change/', data)
    self.assertEqual(response.status_code, 302)
    delay.assert_called_once_with(self.document.pk)


class PopularDocumentsTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    root = Category.objects.create(title='Семья', slug='family')
    group = Category.objects.create(title='Алименты', slug='alimony', parent=root)
    self.documents = []
    for number in range(13):
      leaf = Category.objects.create(title=f'Иск {number}', slug=f'claim-{number}', parent=group)
      self.documents.append(Documents.objects.create(title=f'Иск {number}', slug=f'doc-{number}', category=leaf))

  def test_home_page_list_follows_the_admin_order(self):
    PopularDocument.objects.create(document=self.documents[2], order=1)
    PopularDocument.objects.create(document=self.documents[0], order=0)
    data = self.client.get('/api/categories/popular/').data
    self.assertEqual([item['title'] for item in data], ['Иск 0', 'Иск 2'])
    self.assertEqual(data[0]['url'], '/categories/family/alimony/claim-0')

  def test_admin_stops_adding_at_twelve(self):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    for document in self.documents[:12]:
      PopularDocument.objects.create(document=document)
    self.assertEqual(len(self.client.get('/api/categories/popular/').data), 12)
    self.assertEqual(self.client.get('/admin/categories/populardocument/add/').status_code, 403)
    self.assertEqual(self.client.get('/admin/categories/populardocument/').status_code, 200)


class RedirectTests(TestCase):
  def setUp(self):
    self.client = APIClient()
    self.root = Category.objects.create(title='Семья', slug='family')
    self.group = Category.objects.create(title='Брачный договор', slug='brachnyj-dogovor', parent=self.root)
    self.leaf = Category.objects.create(title='Брачный договор', slug='brachnyj-dogovord', parent=self.group)
    Documents.objects.create(title='Брачный договор', slug='doc', category=self.leaf)

  def redirects(self):
    return dict(Redirect.objects.values_list('old_path', 'new_path'))

  def test_new_slug_redirects_the_old_address(self):
    self.leaf.slug = 'brachnyj-dogovor-2'
    self.leaf.save()
    self.assertEqual(self.redirects(), {
      '/categories/family/brachnyj-dogovor/brachnyj-dogovord': '/categories/family/brachnyj-dogovor/brachnyj-dogovor-2'})
    self.assertEqual(self.client.get('/api/redirects/').data, [{
      'old_path': '/categories/family/brachnyj-dogovor/brachnyj-dogovord',
      'new_path': '/categories/family/brachnyj-dogovor/brachnyj-dogovor-2'}])

  def test_pages_below_move_with_their_parent(self):
    self.group.slug = 'brak'
    self.group.save()
    self.assertEqual(self.redirects(), {
      '/categories/family/brachnyj-dogovor': '/categories/family/brak',
      '/categories/family/brachnyj-dogovor/brachnyj-dogovord': '/categories/family/brak/brachnyj-dogovord'})

  def test_moves_in_a_row_lead_straight_to_the_last_address(self):
    for slug in ('second', 'third'):
      self.leaf.slug = slug
      self.leaf.save()
    target = '/categories/family/brachnyj-dogovor/third'
    self.assertEqual(self.redirects(), {
      '/categories/family/brachnyj-dogovor/brachnyj-dogovord': target,
      '/categories/family/brachnyj-dogovor/second': target})
    # Back to the first address: it is a live page again and is not redirected.
    self.leaf.slug = 'brachnyj-dogovord'
    self.leaf.save()
    self.assertNotIn('/categories/family/brachnyj-dogovor/brachnyj-dogovord', self.redirects())

  def test_other_changes_add_nothing(self):
    self.leaf.title = 'Новое название'
    self.leaf.save()
    self.assertEqual(self.redirects(), {})

  def test_category_change_in_admin_adds_the_redirect(self):
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))
    response = self.client.post(f'/admin/categories/category/{self.leaf.pk}/change/', {
      'title': self.leaf.title, 'slug': 'obrazec', 'parent': self.group.pk, 'description': ''})
    self.assertEqual(response.status_code, 302)
    self.assertEqual(self.redirects(), {
      '/categories/family/brachnyj-dogovor/brachnyj-dogovord': '/categories/family/brachnyj-dogovor/obrazec'})

  def test_manual_redirect_is_normalized(self):
    redirect = Redirect(old_path='https://pravo-dok.ru/categories/old/', new_path='categories/new')
    redirect.full_clean()
    redirect.save()
    self.assertEqual((redirect.old_path, redirect.new_path), ('/categories/old', '/categories/new'))
    with self.assertRaises(ValidationError):
      Redirect(old_path='/a', new_path='/a/').full_clean()


class DamagedFileTests(TestCase):
  def setUp(self):
    self.media = tempfile.TemporaryDirectory()
    self.addCleanup(self.media.cleanup)
    media = override_settings(MEDIA_ROOT=self.media.name)
    media.enable()
    self.addCleanup(media.disable)
    self.leaf = Category.objects.create(title='Лист', slug='leaf')
    self.document = Documents.objects.create(
      title='Документ', slug='doc', category=self.leaf, file=SimpleUploadedFile('doc.docx', docx_bytes()))
    self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com', 'password'))

  def test_check_tells_good_files_from_damaged(self):
    self.assertIsNone(docx_problem(BytesIO(docx_bytes()), 'a.docx'))
    self.assertIn('повреждён', docx_problem(BytesIO(damaged_docx_bytes()), 'a.docx'))
    self.assertEqual(docx_problem(BytesIO(b'<html></html>'), 'a.docx'), 'это не файл Word (.docx)')
    self.assertIsNone(docx_problem(BytesIO(b'%PDF-1.4'), 'a.pdf'))

  def post_document(self, content):
    data = {
      'title': 'Документ', 'slug': 'doc', 'category': self.leaf.pk, 'price': 0, 'description': '', 'pages': '',
      'file': SimpleUploadedFile('upload.docx', content),
      'content-TOTAL_FORMS': 0, 'content-INITIAL_FORMS': 0, 'content-MIN_NUM_FORMS': 0, 'content-MAX_NUM_FORMS': 1,
      'faq-TOTAL_FORMS': 0, 'faq-INITIAL_FORMS': 0, 'faq-MIN_NUM_FORMS': 0, 'faq-MAX_NUM_FORMS': 1000,
    }
    with patch('apps.categories.tasks.make_document_preview.delay'), self.captureOnCommitCallbacks(execute=True):
      return self.client.post(f'/admin/categories/documents/{self.document.pk}/change/', data)

  def test_damaged_upload_is_refused(self):
    stored = self.document.file.name
    response = self.post_document(damaged_docx_bytes())
    self.assertContains(response, 'Файл повреждён')
    self.document.refresh_from_db()
    self.assertEqual(self.document.file.name, stored)
    self.assertEqual(self.post_document(docx_bytes('Исправленный')).status_code, 302)

  def test_damaged_instruction_upload_is_refused(self):
    response = self.client.post('/admin/categories/instructions/add/', {
      'title': 'Как заполнить', 'category': self.leaf.pk, 'file': SimpleUploadedFile('howto.docx', damaged_docx_bytes())})
    self.assertContains(response, 'Файл повреждён')
    self.assertFalse(Instructions.objects.exists())

  def test_document_page_shows_the_file_state(self):
    url = f'/admin/categories/documents/{self.document.pk}/change/'
    self.assertContains(self.client.get(url), 'Файл в порядке')
    with open(self.document.file.path, 'wb') as f:
      f.write(damaged_docx_bytes())
    self.assertContains(self.client.get(url), 'Файл повреждён')

