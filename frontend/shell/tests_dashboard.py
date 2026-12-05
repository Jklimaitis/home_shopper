"""Testes da Tela 1 (Dashboard/homepage) contra uma API falsa, sem banco e sem rede.

Um bloco por critério de aceite do card `TASK-FE-003`:

1. consumo no servidor (BFF): URL da API, bearer e `<script>` não chegam ao
   navegador; cada rota é chamada com o parâmetro que é dela, e nenhum bloco
   herda filtro de outro (P08);
2. nenhum indicador de "economia média" (P02); a diferença de preço vem com a
   data da observação e o total pago é total, não preço por unidade;
3. bloco de cobertura com recorte próprio e rotulado, sem percentual; filtros só
   onde P08 permite (seletor do gasto e janela da variação);
4. estados vazio, carregando (`skeleton`), erro de API e 401 distintos — por
   bloco e na página inteira;
5. limiar ±10% inclusivo na borda exata (10,00 estável; 10,01 alta; −10,00
   estável; −10,01 queda) e ausência de preço sem unidade;
6. preço sempre com unidade-base em toda a tela.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from unittest import mock

from . import api_client, dashboard
from .comparison import STABILITY_BAND_PCT

ROOT = Path(settings.BASE_DIR)

STORE_A = "aaaaaaaa-0000-4000-8000-00000000000a"
STORE_B = "bbbbbbbb-0000-4000-8000-00000000000b"
PRODUCT_A = "11111111-0000-4000-8000-000000000011"
PRODUCT_B = "11111111-0000-4000-8000-000000000012"


# ── Fixtures dos cinco payloads ─────────────────────────────────────────────


def spending_payload(
    months=None,
    *,
    anchor_source="LAST_PURCHASE",
    anchor_month="2026-09",
    end_month=None,
    first_purchase="2026-01-14",
    last_purchase="2026-09-22",
):
    return {
        "scope": {
            "label": (
                "gasto por mês — recorte próprio do titular: 2026-07 a 2026-09, "
                "âncora na última compra (2026-09); 1 mês(es) sem compra na série contam zero"
            ),
            "recut_rule": "P08 = A: recorte proprio e rotulado -- apenas as compras do titular",
            "anchor_rule": "P08 = A: o mes final da serie e o mes da ULTIMA compra",
            "anchor_source": anchor_source,
            "anchor_month": anchor_month,
            "end_month": end_month,
            "window_months": 3,
            "first_month": "2026-07",
            "last_month": "2026-09",
            "first_purchase_date": first_purchase,
            "last_purchase_date": last_purchase,
            "last_purchase_month": "2026-09",
            "ordering": "month ASC",
            "ordering_rule": "do mes mais antigo para o mais recente",
            "currency_rule": "valores monetarios como Decimal (string JSON)",
            "spend_rule": "P02: `amount_paid` somado e gasto, nao economia",
        },
        "months": months
        if months is not None
        else [
            {"month": "2026-07", "month_start": "2026-07-01", "month_end": "2026-07-31", "amount_paid": "120.50", "note_count": 2},
            {"month": "2026-08", "month_start": "2026-08-01", "month_end": "2026-08-31", "amount_paid": "0.00", "note_count": 0},
            {"month": "2026-09", "month_start": "2026-09-01", "month_end": "2026-09-30", "amount_paid": "230.25", "note_count": 1},
        ],
        "total_amount_paid": "350.75",
        "total_notes": 3,
    }


def movements_payload(movements=None, *, window_days=30, total=None, has_more=False):
    rows = movements if movements is not None else [movement()]
    return {
        "scope": {
            "label": (
                f"movimentação de preço — recorte próprio do titular: janela de "
                f"{window_days} dias encerrada em 2026-10-05; "
                f"{len(rows)} de {total if total is not None else len(rows)} par(es) "
                f"produto/loja/unidade"
            ),
            "recut_rule": "P08 = A: bloco com recorte proprio e rotulado",
            "window_days": window_days,
            "as_of": "2026-10-05",
            "window_start": "2026-09-06",
            "window_end": "2026-10-05",
            "window_rule": "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas",
            "comparison_rule": "var_pct e a variacao exata contra a observacao ANTERIOR do mesmo par",
            "ordering": (
                "observed_at DESC, product_name ASC, store_name ASC, base_unit ASC, "
                "product_id ASC, store_id ASC"
            ),
            "ordering_rule": "observacao mais recente primeiro; chave total",
            "limit": 50,
            "returned": len(rows),
            "total": total if total is not None else len(rows),
            "has_more": has_more,
            "threshold_pct": "10.00",
            "threshold_rule": "P06 = A: a faixa de estabilidade e +-10% INCLUSIVO e ela e da TELA",
            "mixed_units_rule": "unidade heterogenea nunca e agregada no mesmo item",
            "mixed_unit_pairs": 0,
            "no_pair_label": "primeira observacao deste par na base: nao existe preco anterior",
            "no_variation_base_label": "o par tem observacao anterior, mas ela nao permite calcular variacao",
            "no_base_label": "sem observacao de preco na janela",
        },
        "movements": rows,
    }


def movement(
    var_pct="11.96",
    *,
    unit="UN",
    state="COMPARED",
    previous="4.99",
    previous_date="2026-09-05",
    observed_at="2026-10-05",
    samples=2,
    pair_unit_count=1,
    name="ARROZ BRANCO TIPO 1 5KG",
):
    return {
        "product_id": PRODUCT_A,
        "product_name": name,
        "store_id": STORE_A,
        "store_name": "Mercado Bom Preço",
        "base_unit": unit,
        "price": "5.59",
        "observed_at": observed_at,
        "previous_price": previous,
        "previous_observed_at": previous_date if previous is not None else None,
        "var_pct": var_pct,
        "samples": samples,
        "gap_days": 30,
        "pair_unit_count": pair_unit_count,
        "state": state,
    }


def alerts_payload(alerts=None, *, total=None, unread=None):
    rows = alerts if alerts is not None else [alert()]
    return {
        "scope": {
            "label": (
                f"alertas de preço — recorte próprio do titular: {len(rows)} de "
                f"{total if total is not None else len(rows)} alerta(s) nesta página"
            ),
            "recut_rule": "P08 = A: bloco com recorte proprio e rotulado",
            "ordering": "created_at DESC, id DESC",
            "ordering_rule": "mais recente primeiro: ORDER BY created_at DESC, id DESC",
            "limit": 50,
            "returned": len(rows),
            "total": total if total is not None else len(rows),
            "unread_total": unread if unread is not None else len(rows),
            "has_more": False,
            "next_cursor": None,
            "threshold_pct": "10.00",
            "threshold_rule": "P06 = A: o alerta nasce quando |variacao| >= 10% INCLUSIVO",
            "structure_missing_label": (
                "alerta sem observacao de preco vinculada: loja, preco, unidade e data "
                "nao estao disponiveis; `message` e texto livre e nao substitui esses campos"
            ),
        },
        "alerts": rows,
    }


def alert(
    *,
    alert_type="PRICE_DROP",
    var_pct="-12.50",
    price="4.49",
    unit="UN",
    store="Mercado Bom Preço",
    observed_at="2026-10-05",
    missing=False,
    read=False,
    message="O preço caiu.",
    alert_id="66666666-0000-4000-8000-000000000001",
):
    return {
        "id": alert_id,
        "product_id": PRODUCT_B,
        "product_name": "LEITE UHT INTEGRAL 1L",
        "alert_type": alert_type,
        "var_pct": var_pct,
        "store_id": None if missing else STORE_A,
        "store_name": None if missing else store,
        "price": None if missing else price,
        "base_unit": None if missing else unit,
        "observed_at": None if missing else observed_at,
        "price_ref_id": None if missing else "77777777-0000-4000-8000-000000000001",
        "structure_state": "PRICE_REF_MISSING" if missing else "OBSERVED",
        "read": read,
        "delivered_at": "2026-10-06T10:00:00-03:00",
        "channel": "in_app",
        "created_at": "2026-10-06T10:00:00-03:00",
        "message": message,
    }


def market_payload(prices=None, *, total=None):
    rows = prices if prices is not None else [market_price()]
    return {
        "scope": {
            "label": (
                f"resumo de mercado — recorte próprio do titular: janela de 30 dias "
                f"encerrada em 2026-10-05; {len(rows)} de "
                f"{total if total is not None else len(rows)} linha(s)"
            ),
            "recut_rule": "P08 = A: bloco com recorte proprio e rotulado",
            "store_mode": "ALL_WITH_OBSERVATIONS",
            "store_ids": [STORE_A, STORE_B],
            "window_days": 30,
            "as_of": "2026-10-05",
            "window_start": "2026-09-06",
            "window_end": "2026-10-05",
            "window_rule": "janela = [as_of - (window_days - 1), as_of]",
            "stores_rule": "lojas do recorte: todas as lojas em que o titular tem observacao",
            "products_rule": "produtos do recorte: os que tem observacao na janela",
            "aggregate_rule": (
                "P04 = A: a linha e por (produto, base_unit) e cada loja contribui com "
                "UMA observacao (a ultima dentro da janela)"
            ),
            "mixed_units_rule": "unidade heterogenea nunca e agregada",
            "mixed_units_label": "produto com mais de uma unidade-base na janela: nenhum preco mediano",
            "no_comparable_label": "uma unica loja com preco nesta unidade na janela",
            "no_base_label": "sem observacao de preco na janela para o recorte",
            "ordering": (
                "state (COMPARABLE, SINGLE_STORE_OBSERVATION, MIXED_UNITS), product_name ASC, "
                "base_unit ASC, product_id ASC"
            ),
            "ordering_rule": "linhas comparaveis primeiro",
            "limit": 50,
            "returned": len(rows),
            "total": total if total is not None else len(rows),
            "has_more": False,
        },
        "coverage": {
            "stores_with_observation": 2,
            "products_with_observation": 1,
            "observations_in_window": 3,
            "earliest_observation_date": "2026-09-20",
            "latest_observation_date": "2026-10-05",
            "coverage_rule": "cobertura DESTE bloco de resumo: NAO e o bloco GET /coverage (G11)",
        },
        "prices": rows,
    }


def market_price(
    *,
    state="COMPARABLE",
    unit="UN",
    median="26.90",
    minimum="24.90",
    stores=None,
    product_unit_count=1,
    name="ARROZ BRANCO TIPO 1 5KG",
):
    stores = (
        stores
        if stores is not None
        else [
            {"store_id": STORE_A, "store_name": "Mercado Bom Preço", "price": "24.90", "observed_at": "2026-10-05", "samples": 2},
            {"store_id": STORE_B, "store_name": "Supermercado Central", "price": "28.90", "observed_at": "2026-10-04", "samples": 1},
        ]
    )
    return {
        "product_id": PRODUCT_A,
        "product_name": name,
        "base_unit": unit,
        "store_count": len(stores),
        "product_unit_count": product_unit_count,
        "state": state,
        "median_price": median if state == "COMPARABLE" else None,
        "min_price": minimum if state == "COMPARABLE" else None,
        "stores": stores,
    }


def coverage_payload(observations=4):
    return {
        "scope": {
            "label": (
                "cobertura de preço — todas as 2 loja(s) com observação do titular, "
                "janela de 30 dias encerrada em 2026-10-05"
            ),
            "store_mode": "ALL_WITH_OBSERVATIONS",
            "store_ids": [STORE_A, STORE_B],
            "window_days": 30,
            "as_of": "2026-10-05",
            "window_start": "2026-09-06",
            "window_end": "2026-10-05",
            "window_rule": "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas",
            "stores_rule": "lojas do recorte: todas as lojas em que o titular tem observacao",
            "products_rule": "produtos do recorte: produtos do titular nas lojas do recorte",
        },
        "products": {"covered": 2, "in_scope": 3},
        "stores": {"covered": 2, "in_scope": 2},
        "observations_in_window": observations,
        "earliest_observation_date": "2026-09-20" if observations else None,
        "latest_observation_date": "2026-10-05" if observations else None,
        "no_base_label": "sem base de preço no recorte",
        "limit_rule": (
            "cobertura e texto de limite (P02): conta quanto do recorte tem preco na "
            "janela; nao e indicador de economia, nao substitui o beneficio financeiro"
        ),
    }


def body_of(response) -> str:
    """Corpo completo, inclusive de resposta em fluxo (renderização progressiva)."""
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content).decode("utf-8")
    return response.content.decode("utf-8")


SECTIONS = ("spending", "movements", "alerts", "market", "coverage")


def block_of(body: str, name: str) -> str:
    """Recorte do documento correspondente a UM bloco, sem os cards de topo.

    Os rótulos dos cards repetem o título de cada bloco; cortar pelo título
    pegaria o card vizinho. O recorte vai do id do bloco até o id do próximo.
    """
    start = body.index(f'id="dash-{name}-title"')
    index = SECTIONS.index(name)
    if index + 1 < len(SECTIONS):
        end = body.index(f'id="dash-{SECTIONS[index + 1]}-title"', start)
    else:
        end = body.index("</main>", start)
    return body[start:end]


class DashboardCase(SimpleTestCase):
    """Base: as cinco leituras substituídas por `unittest.mock`."""

    def _render(
        self,
        *,
        spending=None,
        movements=None,
        alerts=None,
        market=None,
        coverage=None,
        query=None,
        progressive=True,
    ):
        settings_override = override_settings(PROGRESSIVE_LOADING=progressive)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        payloads = {
            "fetch_monthly_spend": spending if spending is not None else spending_payload(),
            "fetch_price_movements": movements if movements is not None else movements_payload(),
            "fetch_price_alerts": alerts if alerts is not None else alerts_payload(),
            "fetch_market_summary": market if market is not None else market_payload(),
            "fetch_coverage": coverage if coverage is not None else coverage_payload(),
        }
        patches = {
            name: mock.patch.object(api_client, name, return_value=value)
            for name, value in payloads.items()
        }
        started = {name: patcher.start() for name, patcher in patches.items()}
        self.addCleanup(lambda: [patcher.stop() for patcher in patches.values()])
        self.mocks = started
        response = self.client.get("/", query or {})
        # O corpo em fluxo é consumido aqui: o gerador roda com a API substituída.
        return response, body_of(response)

    def _render_error(self, error):
        """Todas as cinco leituras falham com o mesmo erro (estado de página)."""
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        names = (
            "fetch_monthly_spend",
            "fetch_price_movements",
            "fetch_price_alerts",
            "fetch_market_summary",
            "fetch_coverage",
        )
        patchers = [mock.patch.object(api_client, name, side_effect=error) for name in names]
        for patcher in patchers:
            patcher.start()
        self.addCleanup(lambda: [patcher.stop() for patcher in patchers])
        return self.client.get("/")


class DashboardBoundaryTests(DashboardCase):
    """1. Fronteira do BFF e recortes independentes (P08 = A)."""

    @override_settings(
        API_BASE_URL="http://api.interno.invalid:8000",
        API_TOKEN="bearer-super-secreto-123456",
    )
    def test_api_url_bearer_and_script_never_reach_the_browser(self):
        for progressive in (True, False):
            with self.subTest(progressive=progressive):
                response, body = self._render(progressive=progressive)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("api.interno.invalid", body)
                self.assertNotIn("bearer-super-secreto-123456", body)
                self.assertNotIn("Bearer ", body)
                self.assertNotIn("<script", body)
                self.assertNotIn("fetch(", body)
                self.assertNotIn("style=", body)

    def test_each_block_is_read_with_its_own_parameter_and_never_inherits_another(self):
        _, body = self._render(query={"months": "12", "end_month": "2026-08", "window_days": "90"})
        self.mocks["fetch_monthly_spend"].assert_called_once_with(12, "2026-08")
        self.mocks["fetch_price_movements"].assert_called_once_with(90)
        # Cobertura, alertas e resumo de mercado NÃO herdam a janela do bloco de
        # variação nem o seletor do bloco de gasto (P08 = A): são chamados no
        # recorte próprio do servidor.
        self.mocks["fetch_coverage"].assert_called_once_with()
        self.mocks["fetch_price_alerts"].assert_called_once_with()
        self.mocks["fetch_market_summary"].assert_called_once_with()
        self.assertIn("90 dias", body)

    def test_the_month_selector_offers_the_holder_history_and_echoes_the_choice(self):
        _, body = self._render(query={"end_month": "2026-08", "months": "3"})
        # Opções: todos os meses entre a primeira e a última compra do titular.
        self.assertIn('value="2026-09"', body)
        self.assertIn('value="2026-01"', body)
        self.assertIn('value="2026-08" selected', body)
        self.assertIn("última compra do titular (padrão da API)", body)

    def test_window_presets_keep_the_spending_selector(self):
        _, body = self._render(query={"end_month": "2026-08", "months": "3", "window_days": "7"})
        self.assertIn("window_days=90&amp;end_month=2026-08&amp;months=3", body)
        self.assertIn('aria-current="true"', body)

    def test_the_navigation_marks_the_dashboard_as_the_current_page(self):
        _, body = self._render()
        self.assertEqual(body.count('aria-current="page"'), 1)

    def test_the_screen_is_read_only(self):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "fetch_monthly_spend", return_value=spending_payload()), mock.patch.object(
            api_client, "fetch_price_movements", return_value=movements_payload()
        ), mock.patch.object(
            api_client, "fetch_price_alerts", return_value=alerts_payload()
        ), mock.patch.object(
            api_client, "fetch_market_summary", return_value=market_payload()
        ), mock.patch.object(
            api_client, "fetch_coverage", return_value=coverage_payload()
        ):
            self.assertEqual(self.client.post("/").status_code, 405)
            self.assertEqual(self.client.head("/").status_code, 200)


class DashboardPriceUnitTests(DashboardCase):
    """2 e 6. Preço nunca sem unidade; total pago não é preço por unidade."""

    PRICE_TAG_RE = re.compile(r'<span class="price-tag">(.*?)</span></span>', re.S)

    def test_every_price_tag_in_the_document_carries_the_base_unit(self):
        _, body = self._render()
        tags = self.PRICE_TAG_RE.findall(body)
        self.assertTrue(tags, "a tela deveria exibir preços nesta fixture")
        for tag in tags:
            with self.subTest(tag=tag[:60]):
                self.assertRegex(tag, r"/UN|/G|/ML")

    def test_money_strings_outside_a_price_tag_are_the_spending_amounts(self):
        _, body = self._render()
        without_tags = self.PRICE_TAG_RE.sub("", body)
        # Dinheiro SEM unidade-base no documento. Só pode ser o bloco de gasto:
        # totais mensais e total do período, que o texto nomeia como total pago.
        unitless = re.findall(
            r"R\$\s*[0-9]+,[0-9]{2}(?!/UN|/G|/ML)", without_tags
        )
        self.assertEqual(
            unitless,
            ["R$ 350,75", "R$ 120,50", "R$ 0,00", "R$ 230,25", "R$ 350,75"],
        )
        # E todo o resto de dinheiro fora de `price-tag` veio com a unidade.
        priced = re.findall(r"R\$\s*[0-9]+,[0-9]{2}(/UN|/G|/ML)", without_tags)
        self.assertTrue(priced, "medias e precos anteriores devem vir com unidade")
        self.assertIn("não é preço por unidade", without_tags)
        self.assertIn("Total no período:", without_tags)

    def test_a_price_without_base_unit_is_not_rendered(self):
        # Item de variação sem unidade declarada: `money()` devolve None e a
        # linha diz que o preço não é exibido em vez de mostrar um número solto.
        movements = movements_payload([movement(unit="")])
        _, body = self._render(movements=movements)
        self.assertIn("Preço não exibido: a resposta não trouxe a unidade-base", body)
        self.assertNotIn("R$ 5,59", body)

        # Alerta com a referência de preço apagada: os quatro campos vêm nulos.
        alerts = alerts_payload([alert(missing=True)])
        _, body = self._render(alerts=alerts)
        self.assertIn("alerta sem observacao de preco vinculada", body)
        self.assertNotIn("R$ 4,49", body)

    def test_the_spending_total_is_a_total_and_says_so(self):
        _, body = self._render()
        self.assertIn("Total no período:", body)
        self.assertIn("total pago nas notas do período — não é preço por unidade", body)
        self.assertIn("R$ 350,75", body)


class DashboardVariationTests(DashboardCase):
    """3 e 5. Faixa de ±10% INCLUSIVA na borda exata (P06 = A)."""

    def test_threshold_edges_are_inclusive(self):
        cases = [
            ("10.00", "estável", "flat", "+10,00%"),
            ("-10.00", "estável", "flat", "\u221210,00%"),
            ("0.00", "estável", "flat", "0,00%"),
            ("10.01", "alta", "up", "+10,01%"),
            ("-10.01", "queda", "down", "\u221210,01%"),
            ("25.00", "alta", "up", "+25,00%"),
            ("-25.00", "queda", "down", "\u221225,00%"),
        ]
        rows = [movement(var_pct=value, name=f"PRODUTO {value}") for value, _, _, _ in cases]
        _, body = self._render(movements=movements_payload(rows))
        block = block_of(body, "movements")
        badges = re.findall(
            r'compare-badge--(up|down|flat)">\s*(?:<svg.*?</svg>)?\s*([a-záê]+) ([+\u2212]?[0-9,]+%)',
            block,
            re.S,
        )
        self.assertEqual(
            badges,
            [(arrow, label, exact) for (_, label, arrow, exact) in cases],
            "a borda de ±10,00% tem de ser estável e 10,01% não",
        )
        self.assertEqual(STABILITY_BAND_PCT.as_tuple().exponent, 0)

    def test_the_screen_says_the_band_is_inclusive(self):
        _, body = self._render()
        self.assertIn("Faixa de estabilidade desta tela: ±10,00%", body)
        self.assertIn("inclusive", body)
        self.assertIn("uma variação de exatamente 10,00% conta como estável", body)

    def test_every_variation_has_arrow_and_textual_label_not_only_colour(self):
        rows = [movement(var_pct="10.01"), movement(var_pct="-10.00", name="OUTRO")]
        _, body = self._render(movements=movements_payload(rows))
        self.assertIn("alta +10,01%", body)
        self.assertIn("estável", body)
        self.assertIn('compare-badge--up', body)
        self.assertIn('compare-badge--flat', body)
        self.assertIn('<svg class="icon icon--16"', body)

    def test_without_a_previous_observation_the_label_comes_from_the_response(self):
        rows = [
            movement(var_pct=None, state="NO_PREVIOUS", previous=None, previous_date=None),
        ]
        _, body = self._render(movements=movements_payload(rows))
        self.assertIn("primeira observacao deste par na base", body)
        # Nenhum badge de variação para um par sem base de comparação: zero
        # afirmaria que o preço não mudou.
        self.assertNotIn("compare-badge--", block_of(body, "movements"))

    def test_mixed_units_are_never_aggregated(self):
        rows = [movement(var_pct="5.00", pair_unit_count=2)]
        _, body = self._render(movements=movements_payload(rows))
        self.assertIn("mais de uma unidade na janela", body)


class DashboardMarketTests(DashboardCase):
    """4. Comparações recentes: preços registrados com data e rótulo."""

    def test_comparable_rows_bring_median_min_and_the_observation_dates(self):
        _, body = self._render()
        self.assertIn("mediana das lojas", body)
        self.assertIn("R$ 26,90/UN", body)
        self.assertIn("menor preço da janela", body)
        self.assertIn("R$ 24,90/UN", body)
        self.assertIn("05/10/2026", body)
        self.assertIn("Mercado Bom Preço", body)

    def test_without_a_comparable_base_the_aggregate_is_absent_and_labelled(self):
        rows = [market_price(state="SINGLE_STORE_OBSERVATION")]
        _, body = self._render(market=market_payload(rows))
        self.assertIn("uma unica loja com preco nesta unidade", body)
        self.assertNotIn("mediana das lojas", body)
        self.assertNotIn("menor preço da janela", body)

    def test_mixed_units_bring_the_mixed_label_and_no_aggregate(self):
        rows = [market_price(state="MIXED_UNITS", product_unit_count=2)]
        _, body = self._render(market=market_payload(rows))
        self.assertIn("mais de uma unidade-base na janela", body)
        self.assertNotIn("mediana das lojas", body)

    def test_the_market_coverage_block_declares_it_is_not_the_coverage_route(self):
        _, body = self._render()
        self.assertIn("Cobertura deste bloco (não é o bloco de cobertura ao final da página)", body)


class DashboardAlertsTests(DashboardCase):
    """3. Alertas com loja, preço, unidade e data; nada vem de `message`."""

    def test_an_observed_alert_shows_store_price_unit_and_date(self):
        _, body = self._render()
        self.assertIn("Mercado Bom Preço", body)
        self.assertIn("R$ 4,49", body)
        self.assertIn('<span class="price-tag__unit">/UN</span>', body)
        self.assertIn("observação de 05/10/2026", body)
        self.assertIn("alerta de queda", body)
        self.assertIn("sem leitura", body)

    def test_a_missing_price_ref_is_declared_and_never_filled_from_message(self):
        alerts = alerts_payload([alert(missing=True,)])
        alerts["alerts"][0]["message"] = "Leite caiu para R$ 1,99 no mercado X"
        _, body = self._render(alerts=alerts)
        self.assertIn("alerta sem observacao de preco vinculada", body)
        # A mensagem aparece como texto de exibição, mas não vira preço/loja/data.
        self.assertIn("Mensagem entregue:", body)
        self.assertNotIn('class="price-tag"', block_of(body, "alerts"))

    def test_an_alert_at_the_exact_threshold_explains_the_stable_classification(self):
        # Alerta de queda em exatamente -10,00%: o alerta nasceu no limiar e a
        # faixa inclusiva classifica como estável. Os dois fatos são declarados.
        _, body = self._render(alerts=alerts_payload([alert(var_pct="-10.00")]))
        self.assertIn("estável", body)
        self.assertIn("O alerta nasceu no limiar", body)

    def test_the_alert_list_says_the_message_is_display_only(self):
        _, body = self._render()
        self.assertIn("Mensagem entregue:", body)


class DashboardCoverageTests(DashboardCase):
    """3. Cobertura em bloco próprio, rotulado, sem percentual (P02)."""

    def test_coverage_is_a_labelled_block_with_its_own_recut(self):
        _, body = self._render()
        self.assertIn("Cobertura de preço do recorte", body)
        self.assertIn("cobertura de preço — todas as 2 loja(s)", body)
        self.assertIn("2 de 3", body)
        self.assertIn("limite de leitura", body)
        self.assertIn("não</span> é indicador de economia", body)

    def test_coverage_never_publishes_a_percentage(self):
        _, body = self._render()
        block = body[body.index("Cobertura de preço do recorte"):]
        self.assertNotRegex(block, r"\d+\s*%")

    def test_a_recut_without_any_observation_says_so_instead_of_zeroing(self):
        _, body = self._render(coverage=coverage_payload(observations=0))
        self.assertIn("sem base de preço no recorte", body)


class DashboardStateTests(DashboardCase):
    """4. Estados distintos: vazio, carregando, erro de API e 401."""

    def test_loading_skeleton_comes_before_the_blocks(self):
        _, body = self._render()
        self.assertIn("Carregando a visão geral", body)
        self.assertIn('class="skeleton', body)
        self.assertLess(
            body.index("Carregando a visão geral"), body.index("dash-cards")
        )

    def test_every_block_has_its_own_empty_state(self):
        _, body = self._render(
            spending=spending_payload([], anchor_source=None, anchor_month=None),
            movements=movements_payload([]),
            alerts=alerts_payload([]),
            market=market_payload([]),
            coverage=coverage_payload(observations=0),
        )
        self.assertIn("Nenhuma compra registrada no período", body)
        self.assertIn("Nenhuma observação de preço na janela", body)
        self.assertIn("Nenhum alerta no recorte", body)
        self.assertIn("Nenhum preço registrado no recorte", body)
        self.assertIn("sem base de preço no recorte", body)
        self.assertNotRegex(body, r"R\$")

    def test_an_unavailable_api_is_503_and_not_an_empty_page(self):
        response = self._render_error(api_client.ApiUnavailable("503"))
        body = body_of(response)
        self.assertEqual(response.status_code, 503)
        self.assertIn("Serviço de dados indisponível", body)
        self.assertIn("API indisponível", body)
        self.assertNotIn("Nenhuma compra registrada no período", body)

    def test_an_unauthorized_api_is_401_with_its_own_text(self):
        response = self._render_error(api_client.ApiUnauthorized("401"))
        body = body_of(response)
        self.assertEqual(response.status_code, 401)
        self.assertIn("Sessão encerrada — é preciso entrar novamente", body)
        self.assertIn("401", body)
        self.assertIn("Entre novamente", body)
        self.assertNotIn("Serviço de dados indisponível", body)

    def test_one_failing_block_does_not_take_the_others_down(self):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(
            api_client, "fetch_monthly_spend", side_effect=api_client.ApiUnavailable("503")
        ), mock.patch.object(
            api_client, "fetch_price_movements", return_value=movements_payload()
        ), mock.patch.object(
            api_client, "fetch_price_alerts", return_value=alerts_payload()
        ), mock.patch.object(
            api_client, "fetch_market_summary", return_value=market_payload()
        ), mock.patch.object(
            api_client, "fetch_coverage", return_value=coverage_payload()
        ):
            response = self.client.get("/")
            body = body_of(response)
        self.assertEqual(response.status_code, 200)
        self.assertIn("O gasto do período não é exibido.", body)
        self.assertIn("Alguns blocos desta visão não puderam ser lidos", body)
        self.assertIn("R$ 4,49", body)  # o bloco de alertas continua na tela
        self.assertNotIn("R$ 350,75", body)  # o bloco que falhou não inventa total

    def test_a_block_error_does_not_recycle_another_blocks_numbers(self):
        _, body = self._render(alerts=alerts_payload([]))
        self.assertIn("Nenhum alerta no recorte", body)
        self.assertIn("R$ 350,75", body)

    def test_invalid_parameters_are_rejected_before_any_read(self):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        cases = [
            {"months": "0"},
            {"months": "25"},
            {"months": "abc"},
            {"end_month": "2026-13"},
            {"end_month": "2026-1"},
            {"end_month": "2026-10-01"},
            {"end_month": "outubro"},
            {"window_days": "0"},
            {"window_days": "366"},
            {"window_days": "abc"},
        ]
        with mock.patch.object(api_client, "fetch_monthly_spend") as spend, mock.patch.object(
            api_client, "fetch_price_movements"
        ) as movements:
            for query in cases:
                with self.subTest(query=query):
                    response = self.client.get("/", query)
                    self.assertEqual(response.status_code, 422)
                    self.assertIn("Pedido inválido", body_of(response))
            spend.assert_not_called()
            movements.assert_not_called()


class DashboardPresentationTests(SimpleTestCase):
    """Regras de apresentação: meses, total e sobriedade do texto."""

    def test_month_text_uses_mm_yyyy_and_keeps_unknown_values(self):
        self.assertEqual(dashboard.month_text("2026-07"), "07/2026")
        self.assertEqual(dashboard.month_text("2026-7"), "2026-7")
        self.assertEqual(dashboard.month_text(None), "")

    def test_month_options_go_from_the_last_purchase_backwards(self):
        options = dashboard.month_options("2025-11-03", "2026-02-10")
        self.assertEqual(
            [option["value"] for option in options],
            ["2026-02", "2026-01", "2025-12", "2025-11"],
        )
        self.assertEqual(options[0]["label"], "02/2026")

    def test_no_month_options_without_a_purchase_history(self):
        self.assertEqual(dashboard.month_options(None, None), [])
        self.assertEqual(dashboard.month_options("2026-05-01", "2026-01-01"), [])

    def test_no_average_savings_anywhere_in_the_screen(self):
        templates = ROOT / "templates"
        for path in templates.rglob("dashboard*.html"):
            with self.subTest(template=str(path.name)):
                content = path.read_text()
                self.assertNotIn("economia média", content.lower())
                self.assertNotIn("Economia média", content)
                self.assertNotIn("economizou", content.lower())

    def test_the_dashboard_css_uses_only_tokens(self):
        tokens = (ROOT.parent / "design_system/tokens.css").read_text()
        defined = set(re.findall(r"(--[\w-]+)\s*:", tokens))
        content = (ROOT / "static/frontend/dashboard.css").read_text()
        used = set(re.findall(r"var\((--[\w-]+)\)", content))
        self.assertFalse(used - defined, f"Undefined tokens: {used - defined}")
        self.assertNotRegex(content, r"#[0-9a-fA-F]{3,8}\b|(?:rgb|hsl)a?\(")

    def test_error_states_are_distinct_and_carry_their_own_status(self):
        statuses = {}
        for kind in ("unavailable", "unauthorized", "forbidden", "not_found", "invalid", "conflict"):
            state = dashboard.error_state(kind, "consequência")
            statuses[kind] = state["status"]
            self.assertTrue(state["title"])
            self.assertIn("consequência", state["message"])
        self.assertEqual(
            statuses,
            {
                "unavailable": 503,
                "unauthorized": 401,
                "forbidden": 403,
                "not_found": 404,
                "invalid": 422,
                "conflict": 409,
            },
        )

    def test_error_kinds_map_to_the_client_exceptions(self):
        cases = [
            (api_client.ApiUnavailable("503"), "unavailable"),
            (api_client.ApiUnauthorized("401"), "unauthorized"),
            (api_client.ApiForbidden("403"), "forbidden"),
            (api_client.ApiNotFound("404"), "not_found"),
            (api_client.ApiInvalidRequest("422"), "invalid"),
            (api_client.ApiConflict("409"), "conflict"),
        ]
        for exc, kind in cases:
            with self.subTest(kind=kind):
                self.assertEqual(dashboard.error_kind(exc), kind)


class DashboardMountedPathTests(SimpleTestCase):
    """U1: sob `/home-shopper`, o seletor de período não pode apontar para a raiz."""

    def test_the_period_form_reverses_the_dashboard_instead_of_hardcoding_root(self):
        from pathlib import Path
        fonte = (Path(__file__).resolve().parents[1]
                 / "templates/components/dashboard_spending.html").read_text(encoding="utf-8")
        self.assertIn("{% url 'shell:dashboard' %}", fonte)
        self.assertNotIn('action="/"', fonte)

    def test_preset_links_respect_the_script_prefix(self):
        from django.urls import get_script_prefix, set_script_prefix
        from .dashboard_views import DEFAULT_MONTHS, _preset_urls
        anterior = get_script_prefix()
        set_script_prefix("/home-shopper/")
        try:
            urls = _preset_urls({"end_month": None, "months": DEFAULT_MONTHS})
        finally:
            set_script_prefix(anterior)
        self.assertTrue(urls)
        for url in urls.values():
            self.assertTrue(url.startswith("/home-shopper/?"), url)


class AlertReadActionTests(DashboardCase):
    """G-03: o alerta da Tela 1 passa a poder ser marcado como lido.

    A escrita é um formulário SSR com CSRF, um por alerta sem leitura, ao lado
    do preço/variação da própria linha (`.dash-line__side`) — o mesmo padrão da
    fila de revisão. O BFF traduz para `POST /price-alerts/{id}/read` e devolve
    o titular à MESMA visão (PRG 303), com aviso do que aconteceu. Nada aqui
    decide por lote e nada é marcado sem o clique.
    """

    def alert_read_url(self, alert_id: str) -> str:
        return reverse("shell:alert_read", args=[alert_id])

    def test_an_unread_alert_shows_one_read_form_in_its_own_row(self):
        unread = alert()
        _, body = self._render(alerts=alerts_payload([unread]))
        block = block_of(body, "alerts")

        self.assertIn(f'id="alerta-{unread["id"]}"', block)
        self.assertIn(f'action="{self.alert_read_url(unread["id"])}"', block)
        self.assertIn("csrfmiddlewaretoken", block)
        self.assertIn('name="retorno"', block)
        self.assertEqual(block.count("Marcar como lido"), 1)

    def test_an_alert_already_read_offers_no_read_form(self):
        lido = alert(read=True)
        _, body = self._render(alerts=alerts_payload([lido]))
        block = block_of(body, "alerts")

        self.assertNotIn("Marcar como lido", block)
        self.assertNotIn(f'action="{self.alert_read_url(lido["id"])}"', block)
        self.assertIn("lido", block)

    def test_one_form_per_unread_alert_and_none_for_the_read_one(self):
        primeiro = alert(alert_id="66666666-0000-4000-8000-000000000001")
        segundo = alert(alert_id="66666666-0000-4000-8000-000000000002")
        terceiro = alert(alert_id="66666666-0000-4000-8000-000000000003", read=True)
        _, body = self._render(alerts=alerts_payload([primeiro, segundo, terceiro]))
        block = block_of(body, "alerts")

        self.assertEqual(block.count("Marcar como lido"), 2)
        self.assertIn(f'action="{self.alert_read_url(segundo["id"])}"', block)
        self.assertNotIn(f'action="{self.alert_read_url(terceiro["id"])}"', block)

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_marking_read_posts_to_the_api_and_returns_to_the_same_view(self):
        alvo = alert()
        with mock.patch.object(
            api_client,
            "mark_price_alert_read",
            return_value={"alert": {**alvo, "read": True}, "changed": True},
        ) as escrita:
            response = self.client.post(
                self.alert_read_url(alvo["id"]),
                {"retorno": "/?months=3&window_days=7"},
            )

        self.assertEqual(response.status_code, 303)
        escrita.assert_called_once_with(alvo["id"])
        location = response["Location"]
        self.assertIn("months=3", location)
        self.assertIn("window_days=7", location)
        self.assertIn("lido=1", location)
        self.assertTrue(location.endswith(f"#alerta-{alvo['id']}"), location)

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_a_second_click_says_nothing_changed_instead_of_claiming_a_write(self):
        alvo = alert(read=True)
        with mock.patch.object(
            api_client,
            "mark_price_alert_read",
            return_value={"alert": alvo, "changed": False},
        ):
            response = self.client.post(
                self.alert_read_url(alvo["id"]), {"retorno": "/"}
            )

        self.assertEqual(response.status_code, 303)
        self.assertIn("lido=0", response["Location"])
        _, body = self._render(query={"lido": "0"})
        self.assertIn("já estava marcado como lido", body)

    def test_a_confirmed_read_is_reported_on_the_returned_view(self):
        _, body = self._render(query={"lido": "1"})
        self.assertIn("Alerta marcado como lido", body)
        self.assertIn("entrega", body.lower())

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_a_refused_read_is_reported_and_the_alert_list_stays_untouched(self):
        alvo = alert()
        with mock.patch.object(
            api_client,
            "mark_price_alert_read",
            side_effect=api_client.ApiNotFound("404"),
        ):
            response = self.client.post(
                self.alert_read_url(alvo["id"]), {"retorno": "/"}
            )

        self.assertEqual(response.status_code, 303)
        self.assertIn("falha=not_found", response["Location"])
        _, body = self._render(query={"falha": "not_found"})
        self.assertIn("não foi gravada", body)
        self.assertIn("pertence a outro", body)

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_an_unavailable_api_is_not_silence(self):
        alvo = alert()
        with mock.patch.object(
            api_client,
            "mark_price_alert_read",
            side_effect=api_client.ApiUnavailable("503"),
        ):
            response = self.client.post(
                self.alert_read_url(alvo["id"]), {"retorno": "/"}
            )

        self.assertIn("falha=unavailable", response["Location"])
        _, body = self._render(query={"falha": "unavailable"})
        self.assertIn("não foi gravada", body)
        self.assertIn("503", body)

    def test_a_malformed_alert_id_never_reaches_the_api(self):
        with mock.patch.object(api_client, "mark_price_alert_read") as escrita:
            response = self.client.post(
                "/alerts/nao-e-um-uuid/read/", {"retorno": "/"}
            )

        escrita.assert_not_called()
        self.assertEqual(response.status_code, 303)
        self.assertIn("falha=invalid", response["Location"])

    def test_the_read_route_refuses_get(self):
        alvo = alert()
        self.assertEqual(self.client.get(self.alert_read_url(alvo["id"])).status_code, 405)

    def test_the_form_on_a_returned_page_does_not_carry_the_previous_notice(self):
        _, body = self._render(query={"lido": "1", "months": "3"})
        block = block_of(body, "alerts")
        self.assertIn('value="/?months=3"', block)
        self.assertNotIn("lido=1", block)

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_the_return_path_cannot_leave_this_host(self):
        alvo = alert()
        with mock.patch.object(
            api_client,
            "mark_price_alert_read",
            return_value={"alert": {**alvo, "read": True}, "changed": True},
        ):
            response = self.client.post(
                self.alert_read_url(alvo["id"]),
                {"retorno": "https://fora.example/roubo"},
            )

        destino = response["Location"].split("#")[0].split("?")[0]
        self.assertEqual(destino, "/")

    def test_the_browser_still_never_sees_the_api_url_or_the_bearer(self):
        with override_settings(
            API_BASE_URL="http://api.interno.invalid:8000",
            API_TOKEN="bearer-super-secreto-123456",
        ):
            _, body = self._render()
        self.assertNotIn("api.interno.invalid", body)
        self.assertNotIn("bearer-super-secreto-123456", body)
        self.assertNotIn("<script", body)


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class ExportLinkTests(SimpleTestCase):
    """O titular baixa os próprios dados: link na Tela 1 e arquivo com cabeçalho."""

    def setUp(self):
        from django.test import Client

        self.client = Client()

    def test_the_dashboard_template_offers_the_download_links(self):
        from pathlib import Path

        corpo = (Path(__file__).resolve().parents[1]
                 / "templates/components/dashboard_body.html").read_text(encoding="utf-8")
        self.assertIn("shell:export_prices", corpo)
        self.assertIn("formato=csv", corpo)
        self.assertIn("formato=json", corpo)

    def test_the_file_comes_as_attachment_without_cache(self):
        with mock.patch.object(api_client, "export_price_refs",
                               return_value=(b"ref_date,produto\n", "text/csv; charset=utf-8")):
            resposta = self.client.get("/export/prices/", {"formato": "csv"})
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("attachment", resposta["Content-Disposition"])
        self.assertEqual(resposta["Cache-Control"], "no-store")
        self.assertIn(b"ref_date", resposta.content)

    def test_unknown_format_falls_back_to_csv(self):
        with mock.patch.object(api_client, "export_price_refs",
                               return_value=(b"a\n", "text/csv")) as chamada:
            self.client.get("/export/prices/", {"formato": "pdf"})
        self.assertEqual(chamada.call_args.args[0], "csv")

    def test_api_unavailable_keeps_the_page_up(self):
        with mock.patch.object(api_client, "export_price_refs",
                               side_effect=api_client.ApiUnavailable("fora")):
            resposta = self.client.get("/export/prices/")
        self.assertEqual(resposta.status_code, 503)
