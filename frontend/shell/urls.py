from django.urls import path
from .views import page

app_name = "shell"
urlpatterns = [
    path("", page, {"screen": "dashboard"}, name="dashboard"),
    path("products/", page, {"screen": "products"}, name="products"),
    path("stores/", page, {"screen": "stores"}, name="stores"),
    path("review/", page, {"screen": "review"}, name="review"),
]
