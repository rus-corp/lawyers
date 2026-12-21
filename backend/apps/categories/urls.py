from django.urls import path

from .views import CategoryView, SubCategoryView, DocumentsView, ParentCategoryView, SearchView, CategoryPathView, CategorySitemapView, CategoryDocumentsView, PopularDocumentsView


app_name = 'categories'



urlpatterns = [
    path('sitemap/', CategorySitemapView.as_view(), name='sitemap'),
    # Above '<str:slug>/', which would take this address for a category.
    path('popular/', PopularDocumentsView.as_view(), name='popular'),
    path('path/<path:category_path>/', CategoryPathView.as_view(), name='category_path'),
    path('', CategoryView.as_view(), name='category'),
    path('documents/<str:slug>/', DocumentsView.as_view(), name='documents'),
    path('parent/<str:slug>/', ParentCategoryView.as_view(), name='parent_category'),
    path('<str:slug>/', SubCategoryView.as_view()),
    path('search/<str:slug>/', SearchView.as_view()),
    path('<str:slug>/documents/', CategoryDocumentsView.as_view(), name='category_documents'),
]