from django.urls import path

from . import compare_views
from .views import page

app_name = "shell"
urlpatterns = [
    path("", page, {"screen": "dashboard"}, name="dashboard"),
    path("products/", page, {"screen": "products"}, name="products"),
    path("stores/", page, {"screen": "stores"}, name="stores"),
    path("review/", page, {"screen": "review"}, name="review"),
    # Tela 2 — comparação de produto lendo a API no servidor (BFF).
    path("compare/", compare_views.search, name="compare_search"),
    path("compare/<uuid:product_id>/", compare_views.compare, name="compare_product"),
]
