from django.urls import path

from . import compare_views
from . import compare_views, store_views
from .views import page

app_name = "shell"
urlpatterns = [
    path("", page, {"screen": "dashboard"}, name="dashboard"),
    path("products/", page, {"screen": "products"}, name="products"),
    # Tela 3 — lojas: lista (cabeçalho) e detalhe da loja, lendo a API no servidor.
    path("stores/", store_views.index, name="stores"),
    path("stores/<str:store_id>/", store_views.detail, name="store_detail"),
    path("review/", page, {"screen": "review"}, name="review"),
    # Tela 2 — comparação de produto lendo a API no servidor (BFF).
    path("compare/", compare_views.search, name="compare_search"),
    path("compare/<uuid:product_id>/", compare_views.compare, name="compare_product"),
]
