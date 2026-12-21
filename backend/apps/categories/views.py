from rest_framework import generics
from rest_framework.response import Response
from django.db.models import Count, Prefetch
from django.shortcuts import get_object_or_404
from django.http import Http404
from rest_framework.views import APIView

from .models import POPULAR_LIMIT, Category, Documents, PopularDocument
from .serializers import CategorySerializer, DocumentsSerializer, DocumentListSerializer, RelatedDocumentSerializer
from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank, TrigramSimilarity
from django.db.models.functions import Greatest
from django.db.models import Value, FloatField, Case, When
from django.db.models.expressions import Case, When
from django.db.models import Q



class SearchView(generics.ListAPIView):
  # queryset = Category.objects.all()
  serializer_class = CategorySerializer

  def get_queryset(self):
    slug = self.kwargs['slug']
    category = get_object_or_404(Category, slug=slug)
    parents = category.get_ancestors(include_self=True)
      # get_ancestors(ascending=False, include_self=False)
    return parents



class CategoryView(generics.ListAPIView):
  serializer_class = CategorySerializer

  def get_queryset(self):
    title = self.request.query_params.get('title')
    if title:
      try:
        vector = SearchVector('title')
        search_query = SearchQuery(title)
        qs = Category.objects.annotate(
          rank=SearchRank(vector, search_query),
          similarity=TrigramSimilarity('title', title),
          contains=Case(
            When(title__icontains=title, then=Value(1.0)),
            default=Value(0.0),
            output_field=FloatField()
          )
        ).annotate(
          best=Greatest('rank', 'similarity', 'contains')
        )
        query_len = len(title)
        threshold = max(0.05, min(0.4, 0.02 * len(title)))
        # if query_len <= 3:
        #   threshold = 0.05
        # elif query_len <= 5:
        #   threshold = 0.08
        # elif query_len <= 9:
        #   threshold = 0.01
        # elif query_len <= 15:
        #   threshold = 0.02
        # elif query_len <= 25:
        #   threshold = 0.04
        # elif query_len <= 40:
        #   threshold = 0.08
        # elif query_len <= 65:
        #   threshold = 0.1
        # else:
        #   threshold = 0.2
        return qs.filter(Q(best__gt=threshold) & (Q(rank__gt=0.0) | Q(similarity__gt=0.1))).order_by('-best', '-rank', '-similarity')[:30]
        # return qs.filter(best__gt=threshold).order_by('-best', '-rank', '-similarity')
      except Exception as e:
        import traceback
        traceback.print_exc()
        raise
      # return Category.objects.filter(title__icontains=title)
    qs = Category.objects.filter(level=0)
    qs = Category.objects.add_related_count(
        qs, Documents, 'category', 'documents_count', cumulative=True
    )
    children_qs = Category.objects.add_related_count(
        Category.objects.all(), Documents, 'category', 'documents_count', cumulative=False
    )
    return qs.prefetch_related(Prefetch('children', queryset=children_qs))



class SubCategoryView(generics.ListAPIView):
  queryset = Category.objects.all()
  serializer_class = CategorySerializer

  def get_queryset(self):
    parent = get_object_or_404(Category, slug=self.kwargs['slug'])
    children = parent.get_children()
    return Category.objects.add_related_count(
        children, Documents, 'category', 'documents_count', cumulative=True
    )
  # def get(self, request, slug):
  #   category = Category.objects.get(slug=slug)
  #   children = category.get_children()
  #   serializer = CategorySerializer(children, many=True)
  #   return Response(serializer.data)


class ParentCategoryView(generics.ListAPIView):
  queryset = Category.objects.all()
  serializer_class = CategorySerializer
  
  def get(self, request, slug):
    category = Category.objects.get(slug=slug)
    parents = Category.objects.filter(level=category.level)
    if parents:
      serializer = CategorySerializer(parents, many=True)
      return Response(serializer.data)
    return Response({"detail": "No previous sibling"}, status=204)



class DocumentsView(generics.RetrieveAPIView):
  serializer_class = DocumentsSerializer

  def get_object(self):
    category = self.kwargs['slug']
    return get_object_or_404(Documents, category__slug=category)

RELATED_COUNT = 4


def related_documents(document):
  """Documents of the same group, then of the same section, picked without a manual list.

  The neighbours that follow the document in the catalog come first, wrapping around, so every
  document of a group is linked from some other page and the choice stays the same between visits.
  """
  group = document.category.parent if document.category else None
  if group is None:
    return []
  siblings = list(Documents.objects
    .filter(category__parent=group, category__level=2)
    .exclude(pk=document.pk)
    .select_related('category').order_by('category__lft'))
  after = [item for item in siblings if item.category.lft > document.category.lft]
  picked = (after + [item for item in siblings if item not in after])[:RELATED_COUNT]
  urls = {item.pk: f'{group.get_url()}/{item.category.slug}' for item in picked}
  if len(picked) < RELATED_COUNT and group.parent_id:
    section = group.parent
    others = (Documents.objects
      .filter(category__tree_id=section.tree_id, category__lft__gt=section.lft, category__rght__lt=section.rght,
              category__level=2)
      .exclude(category__parent=group)
      .select_related('category__parent').order_by('category__lft')[:RELATED_COUNT - len(picked)])
    for item in others:
      picked.append(item)
      urls[item.pk] = f'{section.get_url()}/{item.category.parent.slug}/{item.category.slug}'
  return RelatedDocumentSerializer(picked, many=True, context={'urls': urls}).data


class CategoryPathView(APIView):
  def get(self, request, category_path):
    parts = category_path.split('/')
    category = get_object_or_404(Category, slug=parts[-1])
    if category.get_url() != '/categories/' + category_path:
      raise Http404
    data = CategorySerializer(category).data
    if len(parts) == 3:
      document = get_object_or_404(Documents, category=category)
      return Response({
        'category': data,
        'document': DocumentsSerializer(document).data,
        'related': related_documents(document),
      })
    if len(parts) > 3:
      raise Http404
    return Response({'category': data, 'document': None})


class CategoryDocumentsView(APIView):
  """All documents of a category or subsection in one response."""

  def get(self, request, slug):
    category = get_object_or_404(Category, slug=slug)
    urls = {}
    sections = {}
    for ancestor in category.get_ancestors():
      urls[ancestor.pk] = '/categories/' + ancestor.slug if ancestor.parent_id is None else urls[ancestor.parent_id] + '/' + ancestor.slug
      if ancestor.level == 1:
        sections[ancestor.pk] = {'title': ancestor.title, 'url': urls[ancestor.pk]}
    # Tree order puts every parent before its children.
    for node in category.get_descendants(include_self=True):
      urls[node.pk] = '/categories/' + node.slug if node.parent_id is None else urls[node.parent_id] + '/' + node.slug
      if node.level == 1:
        sections[node.pk] = {'title': node.title, 'url': urls[node.pk]}
      elif node.parent_id in sections:
        sections[node.pk] = sections[node.parent_id]
    # Only third-level categories have a document page of their own.
    documents = (Documents.objects
      .filter(category__tree_id=category.tree_id, category__lft__gte=category.lft, category__rght__lte=category.rght, category__level=2)
      .select_related('category').prefetch_related('tags')
      .order_by('category__lft'))
    serializer = DocumentListSerializer(documents, many=True, context={'urls': urls, 'sections': sections})
    return Response(serializer.data)


class CategorySitemapView(APIView):
  def get(self, request):
    # Tree order puts every parent before its children.
    categories = list(Category.objects.filter(level__lte=2).order_by('tree_id', 'lft'))
    documents = dict(Documents.objects.values_list('category_id', 'updated_at'))
    urls = {}
    changed = {}
    for category in categories:
      urls[category.pk] = '/categories/' + category.slug if category.parent_id is None else urls[category.parent_id] + '/' + category.slug
      changed[category.pk] = max(category.updated_at, documents.get(category.pk, category.updated_at))
    listed = [category for category in categories if category.level < 2 or category.pk in documents]
    # A category or subsection page changes whenever one of its documents does.
    for category in reversed(listed):
      if category.parent_id is not None:
        changed[category.parent_id] = max(changed[category.parent_id], changed[category.pk])
    return Response([{'url': urls[category.pk], 'lastmod': changed[category.pk].isoformat()} for category in listed])


class PopularDocumentsView(APIView):
  """The documents chosen in the admin panel for the home page, in their order."""

  def get(self, request):
    chosen = (PopularDocument.objects
      .filter(document__category__level=2)
      .select_related('document__category')[:POPULAR_LIMIT])
    documents = [item.document for item in chosen]
    urls = {document.pk: document.category.get_url() for document in documents}
    return Response(RelatedDocumentSerializer(documents, many=True, context={'urls': urls}).data)

