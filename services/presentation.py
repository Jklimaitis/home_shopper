"""Medida declarada do cupom: proteção do vínculo, não inferência de identidade."""
from decimal import Decimal
import re


_MEASURE = re.compile(
    r"(?<![\d.,])(?:(?P<pack>\d+)\s*[x×]\s*)?"
    r"(?P<quantity>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>unidades|unid|und|un|rolos|kg|gr|ml|lt|g|l|u)(?![a-z])",
    re.IGNORECASE,
)
_PACK_COUNT = re.compile(r"\bc\s*/\s*(\d+)\b", re.IGNORECASE)
_UNITS = {"kg": ("G", 1000), "gr": ("G", 1), "g": ("G", 1),
          "l": ("ML", 1000), "lt": ("ML", 1000), "ml": ("ML", 1),
          **{unit: ("UN", 1) for unit in ("unidades", "unid", "und", "un", "rolos", "u")}}


class PresentationMeasureConflict(ValueError):
    """Recusa de domínio com mensagem segura para a revisão mostrar."""


# O cupom da SEFAZ imprime a descrição numa coluna de largura fixa e CORTA o que
# não cabe: `... C/30 480G 480G` sai como `... C/3`. O sinal de corte é o maior
# comprimento aparecer em mais de uma linha — uma linha isolada no máximo é só a
# linha mais longa, não coluna. Abaixo de 12 caracteres não há coluna nenhuma.
MIN_TRUNCATION_WIDTH = 12
MIN_TRUNCATION_EVIDENCE = 2


def truncation_width(lengths) -> int | None:
    """Largura da coluna de descrição da nota, quando há evidência de corte."""
    medidas = [n for n in lengths if n]
    if not medidas:
        return None
    maior = max(medidas)
    if maior < MIN_TRUNCATION_WIDTH:
        return None
    repetidas = sum(1 for n in medidas if n == maior)
    return maior if repetidas >= MIN_TRUNCATION_EVIDENCE else None


def declared_measures(description: str) -> list[tuple[Decimal, str]]:
    """Medidas de conteúdo que o cupom declara, já na unidade-base.

    Serve para o matcher NÃO propor candidato cuja apresentação contradiz o que
    está impresso ("500 g" no cupom contra apresentação de 200 g). Devolve lista
    vazia quando não há medida — ausência não é contradição.
    """
    medidas: list[tuple[Decimal, str]] = []
    for match in _MEASURE.finditer(description or ""):
        if match["pack"] is not None:
            # `2X500G` declara duas embalagens: a medida do conteúdo é 500 G.
            pass
        unit, factor = _UNITS[match["unit"].lower()]
        quantidade = Decimal(match["quantity"].replace(",", ".")) * factor
        medidas.append((quantidade.normalize(), unit))
    return medidas


def _count_was_cut(description: str, description_width: int | None) -> bool:
    """A contagem `C/N` termina uma descrição que bate a largura da coluna."""
    if description_width is None or len(description) < description_width:
        return False
    achados = list(_PACK_COUNT.finditer(description))
    return bool(achados) and achados[-1].end() >= len(description.rstrip())


def validate_receipt_measure(description, *, content_kind, content_quantity, content_unit,
                             multipack_quantity=None, description_width=None):
    """Recusa contradição explícita em conteúdo fixo.

    Sem medida não se inventa uma. Peso variável não declara embalagem fixa;
    conteúdo UN não vira volume só porque o saco/pote tem capacidade em litros.
    Pacote e conteúdo individual são distintos: 2 × 100 UN não são 100 UN.

    `description_width` é a largura da coluna impressa daquela nota
    (`truncation_width`): quando a descrição bate a largura e o token de
    contagem termina a string, o cupom pode ter cortado o número (`C/30` ->
    `C/3`) e a contagem não serve de prova. Nesse caso a função devolve um
    aviso em vez de recusar. Devolve lista vazia quando não há nada a avisar.
    """
    avisos: list[str] = []
    if content_kind != "FIXED" or content_quantity is None:
        return avisos
    description = description or ""
    pack = multipack_quantity or 1
    expected = Decimal(str(content_quantity)).normalize()
    matches = list(_MEASURE.finditer(description))
    content_matches = [m for m in matches
                       if (_UNITS[m["unit"].lower()][0] == "UN") == (content_unit == "UN")]
    if len(content_matches) > 1 and (
        re.search(r"\bkit\b", description, re.IGNORECASE)
        or any(re.search(r"\+|\be\b", description[a.end():b.start()], re.IGNORECASE)
               for a, b in zip(content_matches, content_matches[1:]))
    ):
        raise PresentationMeasureConflict(
            "O cupom declara medidas diferentes ou composição de kit; revise o conteúdo "
            "antes de confirmar uma apresentação única."
        )
    counts = {int(m[1]) for m in _PACK_COUNT.finditer(description)}
    has_unit_content = any(_UNITS[m["unit"].lower()][0] == "UN" for m in matches)
    # C/13 sem conteúdo individual é contagem total de peças; C/2 100UN
    # declara dois pacotes com 100 peças CADA, não duas contagens rivais.
    expected_count = (expected * pack if content_unit == "UN" and not has_unit_content
                      else Decimal(pack))
    if counts and counts != {expected_count}:
        if _count_was_cut(description, description_width):
            avisos.append(
                "contagem do cupom não conferida: a descrição termina em "
                f"'C/{', C/'.join(map(str, sorted(counts)))}' e bate a largura da coluna "
                f"({description_width} caracteres), então o número pode estar cortado "
                "(C/30 -> C/3); a quantidade foi tomada da apresentação escolhida"
            )
        else:
            raise PresentationMeasureConflict(
                f"O multipack do cupom ({', '.join(map(str, sorted(counts)))}) "
                f"não corresponde à apresentação ({expected_count:f} unidades). "
                "Selecione a apresentação com a quantidade correta."
            )
    measures = set()
    for match in matches:
        unit, factor = _UNITS[match["unit"].lower()]
        # A capacidade não é conteúdo, mas seu multiplicador ainda conta peças.
        if match["pack"] is not None and int(match["pack"]) != pack:
            raise PresentationMeasureConflict(
                f"O multipack do cupom ({match['pack']}) não corresponde "
                f"à apresentação ({pack} unidades). Selecione o pacote correto."
            )
        # 100 L de capacidade de saco/pote NÃO vira conteúdo de uma peça UN.
        if content_unit == "UN" and unit != "UN":
            continue
        quantity = Decimal(match["quantity"].replace(",", ".")) * factor
        if unit == "UN" and content_unit != "UN":
            # 2UN 500ML: número de frascos e conteúdo, não dimensões rivais.
            if quantity != pack:
                raise PresentationMeasureConflict(
                    f"O multipack do cupom ({quantity:f}) não corresponde "
                    f"à apresentação ({pack} unidades). Selecione o pacote correto."
                )
            continue
        # UN sem multiplicador explícito declara a contagem total; com 2X ou
        # C/2 declara o conteúdo individual, como G/ML.
        target = expected
        if unit == "UN" and match["pack"] is None and not counts:
            target *= pack
        measures.add((quantity, unit, target))
    if len(measures) > 1:
        raise PresentationMeasureConflict(
            "O cupom declara medidas diferentes; revise o conteúdo do kit "
            "antes de confirmar uma apresentação única."
        )
    if not measures:
        return avisos
    quantity, unit, target = measures.pop()
    if unit != content_unit or quantity != target:
        raise PresentationMeasureConflict(
            f"A medida do cupom ({quantity:f} {unit}) não corresponde à apresentação "
            f"selecionada ({target:f} {content_unit}). "
            "Selecione a apresentação com o conteúdo correto; se ela não existir, "
            "solicite o cadastro em vez de confirmar outro tamanho."
        )
    return avisos
