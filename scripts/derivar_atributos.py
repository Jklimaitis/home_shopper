#!/usr/bin/env python3
"""Deriva atributos de categoria a partir do nome do cupom, para revisão humana.

Reaproveita o formato que funcionou em Laticínios e Mercearia: uma linha por
produto, sugestão + confiança por eixo, e colunas vazias para o Jonas decidir.
Nada é gravado no banco — este script só produz a planilha.

Regra de derivação: só o que o nome declara. Abreviação obscura fica **vazia**
(vazio é resposta válida e não contamina família), com observação dizendo por
quê.

Uso:
    python scripts/derivar_atributos.py --categoria limpeza
    python scripts/derivar_atributos.py --categoria higiene
"""
from __future__ import annotations

import argparse
import csv
import os
import pathlib
import re
import subprocess
import sys
import unicodedata

DEST = pathlib.Path.home() / ".local/share/home_shopper/catalogo"
ENV = pathlib.Path.home() / "projects/home_shopper/.env"
PSQL = pathlib.Path.home() / "pg16/usr/lib/postgresql/16/bin/psql"

# (valor, [padrões]) — o primeiro que casar vence, então o específico vem antes.
REGRAS: dict[str, dict[str, list[tuple[str, tuple[str, ...]]]]] = {
    "limpeza": {
        "product_type": [
            ("agua sanitaria", (r"agua san",)),
            ("alcool", (r"\balcool\b", r"\balc\b")),
            ("amaciante", (r"\bamac\b", r"amaciante")),
            ("desinfetante", (r"pinho sol", r"\bdesinf\b")),
            ("detergente", (r"\bdet\b", r"deterg")),
            ("desengordurante", (r"mr musc", r"desengord")),
            ("lustra moveis", (r"lustra m", r"lustra-m")),
            ("limpador", (r"\blimpador\b", r"\bveja\b", r"limpa pedra")),
            ("lava roupas", (r"lava roup", r"\blv rp\b", r"\bqa lv\b")),
            ("sabao em po", (r"\bsc s fort\b",)),
            ("esponja", (r"\besp\b",)),
            ("la de aco", (r"la aco", r"lã de aço")),
            ("inseticida", (r"inset",)),
            ("repelente", (r"repelente",)),
            ("antimofo", (r"evita mofo",)),
            ("odorizador", (r"\bodor\b", r"glade")),
            ("difusor", (r"difusor",)),
            ("saco de lixo", (r"\bsc s fort\b", r"\bsac\b", r"sacola")),
            ("protetor de fogao", (r"prot fog",)),
        ],
        "variant": [
            ("coco", (r"\bcoc\b", r"coco")),
            ("cristal", (r"\bcri\b",)),
            ("cloro", (r"\bcl\b", r"cloro")),
            ("lavanda", (r"lavanda", r"\blav\b")),
            ("limao", (r"limao", r"\blim\b")),
            ("laranja", (r"laran",)),
            ("brisa", (r"brisa",)),
            ("floral", (r"\bflor",)),
            ("natural", (r"natu",)),
            ("madeira", (r"madeira",)),
            ("pinho", (r"pinho",)),
            ("neutro", (r"neutro",)),
        ],
    },
    "carnes": {
        "species": [
            ("ovo", (r"\bovo",)),
            ("frango", (r"frango", r"peito", r"peicampos", r"coxa", r"sobrecoxa", r"\bfile\b", r"asa", r"chicken")),
            ("suino", (r"suin", r"lombo", r"pernil", r"bisteca", r"costelinha", r"bacon", r"torresmo")),
            ("peixe", (r"tilapia", r"salmao", r"peixe", r"camarao")),
            ("bovino", (r"patinho", r"alcatra", r"acem", r"contra", r"picanha", r"moida", r"costela", r"bife", r"miolo", r"panela")),
        ],
        "cut": [
            ("patinho", (r"patinho",)),
            ("alcatra", (r"alcatra",)),
            ("acem", (r"\bacem\b",)),
            ("contrafile", (r"contra",)),
            ("picanha", (r"picanha",)),
            ("moida", (r"moida",)),
            ("costela", (r"costela",)),
            ("bife", (r"\bbife",)),
            ("panela", (r"panela",)),
            ("miolo", (r"miolo",)),
            ("peito", (r"peito",)),
            ("coxa", (r"\bs?coxa\b",)),
            ("file", (r"\bfile",)),
            ("bisteca", (r"bisteca",)),
            ("lombo", (r"lombo",)),
            ("bacon", (r"bacon",)),
            ("torresmo", (r"torresmo",)),
            ("coracao", (r"coracao",)),
        ],
        "seasoning": [
            ("temperado", (r"temperad", r"\bcd\b", r"\bcom tempero")),
        ],
    },
    "hortifruti": {
        "product_type": [
            ("batata baroa", (r"batata baroa",)),
            ("abacate", (r"abacate",)),
            ("abobora", (r"abob",)),
            ("alface", (r"alface",)),
            ("alho poro", (r"alho poro", r"alho poró")),
            ("alho", (r"alho",)),
            ("ameixa", (r"ameixa",)),
            ("amora", (r"amora",)),
            ("banana", (r"banana",)),
            ("batata", (r"batata",)),
            ("berinjela", (r"berinjela",)),
            ("beterraba", (r"beterraba",)),
            ("brocolis", (r"brocolis",)),
            ("caqui", (r"caqui",)),
            ("cebola", (r"cebola",)),
            ("cebolinha", (r"cebolinha",)),
            ("cenoura", (r"cenoura",)),
            ("cereja", (r"cereja",)),
            ("chuchu", (r"chuchu",)),
            ("coentro", (r"coentro",)),
            ("cogumelo", (r"cog ", r"shitake", r"shimeji")),
            ("espinafre", (r"espinafre",)),
            ("gengibre", (r"gengibre",)),
            ("goiaba", (r"goiaba",)),
            ("hortela", (r"hortela",)),
            ("kiwi", (r"kiwi",)),
            ("laranja", (r"laranja",)),
            ("limao", (r"limao",)),
            ("maca", (r"\bmaca\b",)),
            ("mamao", (r"mamao",)),
            ("mandioca", (r"mandioca",)),
            ("manga", (r"manga",)),
            ("maracuja", (r"maracuja",)),
            ("melancia", (r"melancia",)),
            ("melao", (r"melao",)),
            ("mexerica", (r"mexerica",)),
            ("milho", (r"milho",)),
            ("morango", (r"morango",)),
            ("pepino", (r"pepino",)),
            ("pera", (r"\bpera\b",)),
            ("pessego", (r"pessego",)),
            ("pimentao", (r"pimentao",)),
            ("rucula", (r"rucula",)),
            ("salada", (r"salada",)),
            ("salsa", (r"salsa",)),
            ("tomate", (r"tomate",)),
            ("tomilho", (r"tomilho",)),
            ("uva", (r"\buva\b",)),
            ("vagem", (r"vagem",)),
        ],
        "variety": [
            ("maca", (r"banana maca",)),
            ("nanica", (r"nanica",)),
            ("prata", (r"banana prata",)),
            ("cabotia", (r"cabotia",)),
            ("italiano", (r"italian",)),
            ("crespa", (r"crespa",)),
            ("roxo", (r"alho roxo",)),
            ("roxa", (r"cebola roxa",)),
            ("fuyu", (r"fuyu",)),
            ("bahia", (r"bahia",)),
            ("lima", (r"laranja lima",)),
            ("pera", (r"laranja pera",)),
            ("tahiti", (r"tahiti", r"thaiti")),
            ("gala", (r"gala",)),
            ("formosa", (r"formosa",)),
            ("papaya", (r"papaya",)),
            ("palmer", (r"palmer",)),
            ("tommy", (r"tommy",)),
            ("carioca", (r"carioca",)),
            ("morgot", (r"morgot",)),
            ("ponkan", (r"ponkan",)),
            ("japones", (r"japones", r"jap\.")),
            ("willians", (r"willians",)),
            ("grape", (r"grape",)),
            ("crimson", (r"crinson", r"crimson")),
            ("niagara", (r"niagara",)),
            ("nubia", (r"nubia",)),
            ("thompson", (r"thompson",)),
            ("vitoria", (r"vitoria",)),
            ("vermelha", (r"uva verm", r"goiaba verm")),
            ("lavada", (r"batata lavada",)),
            ("importada", (r"importad",)),
            ("orange", (r"orange",)),
            ("avocado", (r"avocado",)),
            ("nacional", (r"\bnac\b", r"nacional")),
            ("organico", (r" org",)),
            ("hidroponico", (r"hidro",)),
        ],
    },
    "bebidas": {
        "type": [
            ("refrigerante", (r"coca", r"pepsi", r"sprite", r"guarana", r"refrig", r"carmona")),
            ("agua", (r"\bag ", r"\bagua\b")),
            ("cerveja", (r"\bcerv\b", r"cerveja")),
            ("cha", (r"\bcha\b",)),
            ("nectar", (r"\bnect", r"nectar")),
            ("suco", (r"\bsuco\b",)),
            ("refresco", (r"refresco",)),
            ("bebida", (r"\bbeb\b",)),
        ],
    },
    "padaria": {
        "type": [
            ("pao de queijo", (r"pao qj", r"pao de queijo")),
            ("pao frances", (r"pao frances",)),
            ("baguete", (r"baguete",)),
            ("pao sirio", (r"sirio",)),
            ("pao de hamburguer", (r"\bhamb", r"\baust\b", r"brioche")),
            ("rosca", (r"\brosq", r"rosca")),
            ("pao de forma", (r"pao for", r"forma", r"panco", r"pullman", r"visconti", r"wickbold")),
        ],
    },
    "higiene": {
        "product_type": [
            ("papel higienico", (r"papel hig",)),
            ("toalha umedecida", (r"toal umed",)),
            ("absorvente", (r"absorv",)),
            ("fralda", (r"fralda",)),
            ("desodorante", (r"antitransp", r"desodor", r"\bcr\.?dove\b")),
            ("pasta de dente", (r"\bcr den\b", r"creme dental")),
            ("shampoo", (r"\bpalm sh\b", r"\bsh \b", r"shamp")),
            ("condicionador", (r"condicion",)),
            ("sabonete", (r"\bsab\b", r"\bsbt\b", r"sabonete")),
            ("haste flexivel", (r"hastes",)),
            ("creme", (r"\bcr \b",)),
            ("hidratante", (r"hidrat",)),
        ],
        "variant": [
            ("neutro", (r"neutro",)),
            ("karite", (r"karit",)),
            ("cacau", (r"cacau",)),
            ("coco", (r"\bcoc\b", r"coco")),
            ("macadamia", (r"macad",)),
            ("bambu", (r"bambu",)),
            ("anticaspa", (r"anticaspa",)),
            ("2 em 1", (r"sh\+co", r"2x1")),
        ],
    },
}

CABECALHO_BASE = ["product_id", "nome", "marca", "base_unit", "conteudo_quantidade",
                  "conteudo_unidade"]


def conectar_env() -> dict[str, str]:
    return dict(
        line.strip().split("=", 1)
        for line in ENV.read_text().splitlines()
        if "=" in line and not line.strip().startswith("#")
    )


def consultar_sql(categoria: str) -> str:
    return f"""
select distinct on (p.id) p.id::text, p.name, coalesce(p.brand,''), p.base_unit::text,
       coalesce(pr.content_quantity::text,''), coalesce(pr.content_unit::text,'')
  from products p
  join categories c on c.id = p.category_id
  left join presentations pr on pr.product_id = p.id
 where lower(btrim(c.name)) = '{categoria}' and p.merged_into is null
 order by p.id, pr.created_at
"""


def ler_banco(categoria: str) -> list[dict]:
    env = dict(os.environ)
    env["PGPASSWORD"] = conectar_env()["DB_PASSWORD"].strip('"')
    env["LD_LIBRARY_PATH"] = ("/home/hermes/pg16/usr/lib/x86_64-linux-gnu:"
                              "/home/hermes/pg16/usr/lib/postgresql/16/lib")
    saida = subprocess.run(
        [str(PSQL), "-h", "/home/hermes", "-U", "home_shopper", "-d", "home_shopper",
         "-At", "-F", "\t", "-c", consultar_sql(categoria)],
        capture_output=True, text=True, env=env, check=True,
    ).stdout
    linhas = []
    for bruto in saida.splitlines():
        if bruto.strip():
            pid, nome, marca, un, qtd, uq = bruto.split("\t")
            linhas.append({"id": pid, "nome": nome, "marca": marca,
                           "base_unit": un, "qtd": qtd, "uq": uq})
    return linhas


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto.lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def derivar(nome: str, regras: dict) -> dict:
    texto = normalizar(nome)
    saida = {}
    for eixo, lista in regras.items():
        valor, confianca = "", "vazio"
        for candidato, padroes in lista:
            if any(re.search(p, texto) for p in padroes):
                valor, confianca = candidato, "alta"
                break
        saida[eixo] = valor
        saida[f"{eixo}_conf"] = confianca
    return saida


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--categoria", required=True, choices=sorted(REGRAS))
    args = ap.parse_args()
    categoria = args.categoria
    regras = REGRAS[categoria]

    linhas = ler_banco(categoria)
    DEST.mkdir(parents=True, exist_ok=True)
    destino = DEST / f"atributos-{categoria}-2026-11-30.csv"
    eixos = list(regras)
    cabecalho = CABECALHO_BASE + [f"{e}_sugerido" for e in eixos] + \
                [f"{e}_confianca" for e in eixos] + ["observacao"] + eixos
    with destino.open("w", encoding="utf-8-sig", newline="") as fh:
        escritor = csv.writer(fh, delimiter=";")
        escritor.writerow(cabecalho)
        for l in linhas:
            d = derivar(l["nome"], regras)
            obs = "" if all(d[e] for e in eixos) else "eixo sem valor no nome — preencher ou deixar vazio"
            escritor.writerow([l["id"], l["nome"], l["marca"], l["base_unit"], l["qtd"],
                               l["uq"]] + [d[e] for e in eixos] +
                              [d[f"{e}_conf"] for e in eixos] + [obs] + [""] * len(eixos))
    print(f"csv: {destino}")
    print(f"produtos: {len(linhas)} | " + " | ".join(
        f"{e} sugerido: {sum(1 for l in linhas if derivar(l['nome'], regras)[e])}" for e in eixos))
    return 0


if __name__ == "__main__":
    sys.exit(main())
