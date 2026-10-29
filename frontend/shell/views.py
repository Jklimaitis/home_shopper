"""Shell placeholders only: no API calls, calculated metrics or DB access."""
from django.shortcuts import render
from django.views.decorators.http import require_safe

SCREENS = {
    "dashboard": {
        "label": "Visão geral",
        "title": "Suas compras, em perspectiva.",
        "description": "Acompanhe preços, compare lojas e revise suas notas em um só lugar.",
        "empty_title": "Seu resumo começa com suas notas",
        "empty_description": "Totais, variações e comparações aparecerão aqui quando a integração de dados estiver disponível.",
        "next_screen": "review", "next_label": "Conhecer a revisão de notas",
    },
    "products": {
        "label": "Comparar produtos",
        "title": "O mesmo produto. Preços lado a lado.",
        "description": "Espaço reservado para comparação por unidade-base, histórico e produtos similares.",
        "empty_title": "A comparação será conectada ao catálogo",
        "empty_description": "Nenhum produto ou preço foi carregado. A seleção e a busca dependem da integração com a API.",
        "next_screen": "stores", "next_label": "Conhecer a tela de lojas",
    },
    "stores": {
        "label": "Lojas",
        "title": "Conheça os preços de cada loja.",
        "description": "Espaço reservado para os produtos de uma loja e sua posição nas comparações.",
        "empty_title": "Nenhuma loja foi carregada",
        "empty_description": "Nome, localização e lista de produtos serão exibidos após a seleção de uma loja pela integração.",
        "next_screen": "products", "next_label": "Conhecer a comparação de produtos",
    },
    "review": {
        "label": "Revisão de notas",
        "title": "Cada item, com a sua confirmação.",
        "description": "Espaço reservado para revisar correspondências e divergências das notas fiscais.",
        "empty_title": "A fila de revisão ainda não está conectada",
        "empty_description": "Nenhuma nota foi consultada. Confirmar, recusar e consolidar itens não estão disponíveis neste esqueleto.",
        "next_screen": "dashboard", "next_label": "Voltar à visão geral",
    },
}


@require_safe
def page(request, screen):
    return render(request, "pages/placeholder.html", {
        "page": SCREENS[screen], "screens": SCREENS,
        "current_screen": screen, "query": request.GET.get("q", ""),
    })
