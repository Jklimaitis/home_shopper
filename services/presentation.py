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


def validate_receipt_measure(description, *, content_kind, content_quantity, content_unit,
                             multipack_quantity=None):
    """Recusa contradição explícita em conteúdo fixo.

    Sem medida não se inventa uma. Peso variável não declara embalagem fixa;
    conteúdo UN não vira volume só porque o saco/pote tem capacidade em litros.
    Pacote e conteúdo individual são distintos: 2 × 100 UN não são 100 UN.
    """
    if content_kind != "FIXED" or content_quantity is None:
        return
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
        return
    quantity, unit, target = measures.pop()
    if unit != content_unit or quantity != target:
        raise PresentationMeasureConflict(
            f"A medida do cupom ({quantity:f} {unit}) não corresponde à apresentação "
            f"selecionada ({target:f} {content_unit}). "
            "Selecione a apresentação com o conteúdo correto; se ela não existir, "
            "solicite o cadastro em vez de confirmar outro tamanho."
        )
