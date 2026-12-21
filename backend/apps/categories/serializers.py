from rest_framework import serializers

from .models import Category, DocumentContent, DocumentFAQ, Documents, Instructions, Lawyer


class CategorySerializer(serializers.ModelSerializer):
  url = serializers.CharField(source='get_url', read_only=True)
  breadcrumbs = serializers.ListField(source='get_breadcrumbs', read_only=True)
  documents_count = serializers.IntegerField(read_only=True)
  
  class Meta:
    model = Category
    fields = ('id', 'title', 'slug', 'description', 'documents_count', 'url', 'breadcrumbs')



class LawyerSerializer(serializers.ModelSerializer):

  class Meta:
    model = Lawyer
    fields = ('name', 'position', 'experience', 'photo')


class DocumentContentSerializer(serializers.ModelSerializer):
  reviewed_by = LawyerSerializer(read_only=True)

  class Meta:
    model = DocumentContent
    fields = ('seo_title', 'seo_description', 'h1', 'lead', 'when_needed', 'whats_inside', 'legal_basis',
              'filing', 'attachments', 'preview', 'reviewed_by', 'reviewed_at')


class DocumentFAQSerializer(serializers.ModelSerializer):

  class Meta:
    model = DocumentFAQ
    fields = ('question', 'answer')


class DocumentsSerializer(serializers.ModelSerializer):
  category = CategorySerializer(read_only=True)
  url = serializers.CharField(source='category.get_url', read_only=True)
  tags = serializers.SlugRelatedField(many=True, read_only=True, slug_field='title')
  content = serializers.SerializerMethodField()
  faq = DocumentFAQSerializer(many=True, read_only=True)
  preview = serializers.SerializerMethodField()
  has_instructions = serializers.SerializerMethodField()
  
  class Meta:
    model = Documents
    fields = ('id', 'title', 'slug', 'category', 'price', 'url', 'description', 'pages', 'tags', 'content', 'faq',
              'preview', 'has_instructions')

  def get_content(self, document):
    content = getattr(document, 'content', None)
    return DocumentContentSerializer(content).data if content else None

  def get_preview(self, document):
    # A path on the site itself, served by nginx from /media/.
    if not document.preview_image:
      return None
    return {'url': document.preview_image.url, 'width': document.preview_width, 'height': document.preview_height}

  def get_has_instructions(self, document):
    # The same instructions the letter attaches: those of the document's category and its parents.
    if not document.category:
      return False
    return (Instructions.objects
      .filter(category__in=document.category.get_ancestors(include_self=True))
      .exclude(file='').exists())


class RelatedDocumentSerializer(serializers.ModelSerializer):
  url = serializers.SerializerMethodField()

  class Meta:
    model = Documents
    fields = ('id', 'title', 'url', 'description', 'pages')

  def get_url(self, document):
    return self.context['urls'][document.pk]



class DocumentListSerializer(serializers.ModelSerializer):
  # URLs and sections come from maps built once per request, so the list costs no query per document.
  url = serializers.SerializerMethodField()
  section = serializers.SerializerMethodField()
  tags = serializers.SlugRelatedField(many=True, read_only=True, slug_field='title')

  class Meta:
    model = Documents
    fields = ('id', 'title', 'slug', 'price', 'url', 'description', 'pages', 'tags', 'section')

  def get_url(self, document):
    return self.context['urls'][document.category_id]

  def get_section(self, document):
    return self.context['sections'].get(document.category_id)