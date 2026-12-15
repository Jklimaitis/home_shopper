from django.urls import path

from . import (catalog_views, compare_views, dashboard_views, review_views,
               store_views, upload_views)
from .auth_views import login_view, logout_view, register_view, resend_view, verify_view
from .views import page

app_name = "shell"
urlpatterns = [
    # Autenticação do BFF: o único lugar onde nasce/destrói a sessão.
    path("auth/login/", login_view, name="login"),
    path("auth/logout/", logout_view, name="logout"),
    # Cadastro (db/031): a conta nasce pendente e só entra depois de confirmar.
    path("auth/register/", register_view, name="register"),
    path("auth/register/resend/", resend_view, name="resend_verification"),
    path("auth/verify/<str:token>/", verify_view, name="verify_email"),
    # Tela 1 — visão geral (Dashboard), lendo as cinco rotas no servidor (BFF).
    path("", dashboard_views.index, name="dashboard"),
    # Marcar UM alerta como lido: escrita por formulário SSR (CSRF), do titular.
    # O BFF traduz para `POST /price-alerts/{id}/read` e devolve à visão (PRG).
    path("alerts/<str:alert_id>/read/", dashboard_views.mark_alert_read,
         name="alert_read"),
    # Exportação do titular (LGPD): arquivo, não tela. Exige sessão como o resto.
    path("export/prices/", dashboard_views.export_prices, name="export_prices"),
    path("products/", compare_views.search, name="products"),
    # Tela 3 — lojas: lista (cabeçalho) e detalhe da loja, lendo a API no servidor.
    path("stores/", store_views.index, name="stores"),
    path("stores/<str:store_id>/", store_views.detail, name="store_detail"),
    # Curadoria do catálogo — só admin (a API decide; a página não guarda lista).
    path("catalog/requests/", catalog_views.index, name="catalog_requests"),
    path("catalog/requests/<str:request_id>/apply/", catalog_views.apply,
         name="catalog_request_apply"),
    path("catalog/requests/<str:request_id>/reject/", catalog_views.reject,
         name="catalog_request_reject"),
    path("catalog/requests/<str:request_id>/link/", catalog_views.link,
         name="catalog_request_link"),
    path("catalog/products/<str:product_id>/rename/", catalog_views.rename,
         name="catalog_product_rename"),
    path("catalog/products/<str:product_id>/edit/", catalog_views.edit,
         name="catalog_product_edit"),
    # Tela 4 — revisão (staging): fila por nota, revisão e confirmação no detalhe.
    path("review/", review_views.queue, name="review"),
    # Envio do PDF da nota — declarado antes de `review/<id>/` para não ser
    # capturado como identificador de recibo.
    path("review/upload/", upload_views.upload, name="upload"),
    path("review/<str:receipt_id>/", review_views.detail, name="review_detail"),
    # Escrita por formulário SSR (CSRF): uma decisão por linha e a consolidação
    # da nota como etapa separada. Nada aqui decide em massa.
    path(
        "review/<str:receipt_id>/lines/<str:line_id>/decide/",
        review_views.decide,
        name="review_decide",
    ),
    # Reabrir uma linha decidida: também é escrita por formulário SSR, do titular.
    path(
        "review/<str:receipt_id>/lines/<str:line_id>/reopen/",
        review_views.reopen,
        name="review_reopen",
    ),
    path(
        "review/<str:receipt_id>/consolidate/",
        review_views.consolidate,
        name="review_consolidate",
    ),
    path(
        "review/<str:receipt_id>/confirm-proposals/",
        review_views.confirm_proposals,
        name="review_confirm_proposals",
    ),
    # Tela 2 — comparação de produto lendo a API no servidor (BFF).
    path("compare/", compare_views.search, name="compare_search"),
    path("compare/<uuid:product_id>/", compare_views.compare, name="compare_product"),
]
