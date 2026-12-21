import logging

from django.contrib import admin, messages
from django.db import transaction
from django.utils.html import format_html
from mptt.admin import MPTTModelAdmin
from .files import broken_file_message, docx_problem
from .forms import DocumentForm, CategoryAdminForm, InstructionAdminForm

from .models import POPULAR_LIMIT, Category, DocumentContent, DocumentFAQ, Documents, Instructions, Lawyer, PopularDocument, Tag

admin.site.site_header = 'Управление проектом Правовые документы'
admin.site.site_title = 'Правовые документы Admin'
admin.site.index_title = 'Админ панель'



@admin.register(Category)
class CategoryAdmin(MPTTModelAdmin):
    mptt_indented_field = 'title'
    list_display = ('pk', 'title', 'slug', 'parent')
    prepopulated_fields = {'slug': ('title',)}
    list_display_links = ('pk', 'title', 'slug')
    search_fields = ('title',)
    list_filter = ('parent',)
    # ordering = ('parent',)
    mptt_level_indent = 40
    form = CategoryAdminForm
    actions = ["change_price"]

    @admin.action(description="Изменить цену на подкатегории и документы")
    def change_price(self, request, queryset):
        from django import forms
        from django.contrib import messages
        from django.shortcuts import render

        class PriceForm(forms.Form):
            new_price = forms.IntegerField(label="Новая цена", min_value=0)
        if request.method == 'POST':
            form = PriceForm(request.POST)
            if form.is_valid():
                new_price = form.cleaned_data['new_price']
                print('new_price', new_price)
                count = 0
                for category in queryset:
                    children = category.get_descendants(include_self=True)
                    docs = Documents.objects.filter(category__in=children)
                    count += docs.update(price=new_price)
                messages.success(request, f"Обновлено {count} документов.")
                return
            else:
                messages.error(request, "Форма заполнена неверно. Пожалуйста, исправьте ошибки.")
        else:
            form = PriceForm()
        return render(request, 'admin/set_price.html', context={'form': form, 'categories': queryset})




class DocumentContentInline(admin.StackedInline):
    model = DocumentContent
    can_delete = False
    max_num = 1
    fieldsets = (
        ('Для поисковиков', {'fields': ('seo_title', 'seo_description', 'h1')}),
        ('Текст страницы', {
            'fields': ('lead', 'when_needed', 'whats_inside', 'legal_basis', 'filing', 'attachments', 'preview'),
            'description': 'Пустые разделы на сайте не показываются.',
        }),
        ('Проверка юристом', {'fields': ('reviewed_by', 'reviewed_at')}),
    )


class DocumentFAQInline(admin.StackedInline):
    model = DocumentFAQ
    extra = 1
    fields = ('question', 'answer', 'order')


@admin.register(Lawyer)
class LawyerAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'position')
    list_display_links = ('id', 'name')
    prepopulated_fields = {'slug': ('name',)}
    search_fields = ('name',)


logger = logging.getLogger('django')


def queue_preview(document_id):
    # Imported here: the task module pulls in the converter, which the admin does not need otherwise.
    from .tasks import make_document_preview
    try:
        make_document_preview.delay(document_id)
        return True
    except Exception as e:
        logger.error(f'Превью документа {document_id} не поставлено в очередь: {e}')
        return False


class PreviewFilter(admin.SimpleListFilter):
    title = 'превью'
    parameter_name = 'preview'

    def lookups(self, request, model_admin):
        return (('yes', 'Есть'), ('no', 'Нет'))

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.exclude(preview_image='')
        if self.value() == 'no':
            return queryset.filter(preview_image='')
        return queryset


@admin.register(Documents)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ('id', 'category', 'title', 'price', 'pages', 'has_preview')
    prepopulated_fields = {'slug': ('title',)}
    list_display_links = ('id', 'title', 'category')
    search_fields = ('title',)
    list_filter = (PreviewFilter, 'title')
    autocomplete_fields = ('tags',)
    form = DocumentForm
    inlines = (DocumentContentInline, DocumentFAQInline)
    readonly_fields = ('file_state', 'preview')
    actions = ('remake_preview',)

    @admin.display(description='Превью', boolean=True)
    def has_preview(self, document):
        return bool(document.preview_image)

    @admin.display(description='Проверка файла')
    def file_state(self, document):
        if not document.file:
            return '—'
        try:
            problem = docx_problem(document.file.path, document.file.name)
        except OSError:
            return format_html('<b style="color:#C62828">{}</b>', 'Файла нет на сервере — загрузите его заново.')
        if problem:
            return format_html('<b style="color:#C62828">{}</b>', broken_file_message(problem))
        return 'Файл в порядке'

    @admin.display(description='Превью первой страницы')
    def preview(self, document):
        if not document.preview_image:
            return 'Появится через минуту после загрузки файла.' if document.file else '—'
        return format_html('<img src="{}" alt="" style="max-width:260px;border:1px solid #ddd">', document.preview_image.url)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.file and ('file' in form.changed_data or not obj.preview_image):
            transaction.on_commit(lambda: queue_preview(obj.pk))

    @admin.action(description='Пересоздать превью первой страницы')
    def remake_preview(self, request, queryset):
        queued = sum(queue_preview(document.pk) for document in queryset.exclude(file=''))
        level = messages.SUCCESS if queued else messages.ERROR
        self.message_user(request, f'Поставлено в очередь: {queued}. Картинки появятся через минуту-две.', level)

    # def form_field_for_foreignkey(self, db_field, request, **kwargs):
    #     if db_field.name == "category":
    #         kwargs["queryset"] = Category.objects.all()
    #     return super().form_field_for_foreignkey(db_field, request, **kwargs)
    
    # def get_queryset(self, request):
    #     categories = Category.objects.filter(documents__isnull=False)
    #     return categories


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'slug')
    list_display_links = ('id', 'title')
    prepopulated_fields = {'slug': ('title',)}
    search_fields = ('title',)


@admin.register(Instructions)
class InstructionsAdmin(admin.ModelAdmin):
    list_display = ('id', 'category', 'title',)
    form = InstructionAdminForm


@admin.register(PopularDocument)
class PopularDocumentAdmin(admin.ModelAdmin):
    list_display = ('document', 'order')
    list_editable = ('order',)
    autocomplete_fields = ('document',)

    def changelist_view(self, request, extra_context=None):
        count = PopularDocument.objects.count()
        if count < 8:
            self.message_user(request, f'На главной показывается {count} из 8–12 документов. Добавьте ещё.', messages.WARNING)
        return super().changelist_view(request, extra_context)

    # The block on the home page holds at most this many.
    def has_add_permission(self, request):
        return PopularDocument.objects.count() < POPULAR_LIMIT and super().has_add_permission(request)

