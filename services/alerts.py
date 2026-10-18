#!/usr/bin/env python3
"""Camada de comunicacao (D5) -- avaliacao de alertas de preco, MVP in-app.

Fonte normativa: `docs/superpowers/specs/2026-10-05-alertas-e-resumo-de-mercado.md`
(aprovada em 2026-10-05), §2.2 (movimento valido), §5 (o que dispara, canal,
silencio e dedup), §6.1 (minimo de amostras) e §7/§9 (modelagem e MVP).

O que este modulo faz
---------------------
Le `v_price_movements` (db/023) e decide quais movimentos viram alerta:

    alerta = movimento valido  (duas observacoes a <= 30 d uma da outra)
           + >= 3 observacoes na janela de 30 d  (§6.1: notificar exige 3)
           + |var_pct| >= 10%                   (§2.2: abaixo disso e ruido)
           + observacao recente (<= 30 d da ancora do titular, §5.3.3)
           + sem alerta do mesmo (produto, tipo) nos ultimos 7 dias (§5.3.1)
           + no maximo 1 alerta por titular por dia (digest, §5.3.2)

O que ele NAO faz
-----------------
* Nao envia e-mail: o MVP e badge in-app e nao existe opt-in no schema (§5.2).
* Nao gera `BEST_PRICE`: o proprio §5.1 registra que nao ha historico de
  avaliacao para dizer que a loja mais barata mudou. Com 2 produtos elegiveis
  e nenhum recente, gerar esse alerta hoje seria inventar evento. Fica para o
  proximo ciclo, junto com a cobertura.
* Nao usa CURRENT_DATE: a ancora e `max(ref_date)` do titular ou um `as_of`
  explicito. Um job que muda de resultado conforme o dia nao e testavel.

Decisoes de implementacao que a spec nao fixa
---------------------------------------------
* A chave de dedup inclui o titular. O indice UNIQUE de `price_alerts.dedup_key`
  e global na tabela; sem o `user_id` na string, dois titulares com o mesmo
  produto na mesma semana colidiriam e o segundo alerta seria descartado.
* A semana ISO e a da **observacao** (`ref_date`), nao a do processamento:
  reprocessar a mesma nota amanha tem de cair na mesma chave.
* "1 por dia" usa a data do processamento (`now`), que e quando o alerta sai.
  Em `dry_run`, nada e gravado e o plano mostra o que sairia.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Iterable, Sequence
from uuid import UUID

ALERT_DROP = "PRICE_DROP"
ALERT_RISE = "PRICE_RISE"
ALERT_BEST = "BEST_PRICE"  # reservado: nao gerado nesta fatia (ver docstring)

CHANNEL_IN_APP = "in_app"

THRESHOLD_PCT = Decimal("10")      # §2.2: abaixo disso e ruido de captura
MAX_GAP_DAYS = 30                  # §2.2: movimento valido
MIN_SAMPLES_TO_NOTIFY = 3          # §6.1: notificar exige 3 observacoes
PAIR_SILENCE_DAYS = 7              # §5.3.1: 1 por (titular, produto, tipo)/7 d
GLOBAL_SILENCE = timedelta(hours=24)  # §5.3.2: 1 por titular por dia
MOVEMENT_MAX_AGE_DAYS = 30         # §5.3.3: candidato velho nao alerta


@dataclass(frozen=True)
class Movement:
    """Um movimento valido lido de `v_price_movements`."""

    price_ref_id: UUID
    product_id: UUID
    product_name: str
    store_id: UUID
    store_name: str
    ref_date: date
    prev_date: date
    base_price: Decimal
    prev_price: Decimal
    gap_days: int
    var_pct: Decimal
    samples_30d: int


@dataclass(frozen=True)
class PlannedAlert:
    """Um alerta decidido, ainda nao gravado."""

    user_id: UUID
    movement: Movement
    alert_type: str
    dedup_key: str
    channel: str = CHANNEL_IN_APP


@dataclass(frozen=True)
class Evaluation:
    """Resultado de uma avaliacao, com o motivo de cada descarte.

    `deferred` existe porque o silencio global descarta candidatos que NAO
    estao errados: eles apenas chegaram no mesmo dia que outro alerta. O
    operador precisa ver a diferenca entre "nao e movimento" e "fica para
    amanha".
    """

    planned: tuple[PlannedAlert, ...]
    deferred: tuple[PlannedAlert, ...]
    considered: int


def classify(var_pct: Decimal | None) -> str | None:
    """Tipo do alerta pelo limiar de +-10%, ou None quando nao ha variacao.

    `None` e o estado honesto de "sem base de comparacao" (§2.2) -- nunca
    'STABLE', que afirmaria que o preco nao mudou.
    """
    if var_pct is None:
        return None
    value = Decimal(var_pct)
    if value <= -THRESHOLD_PCT:
        return ALERT_DROP
    if value >= THRESHOLD_PCT:
        return ALERT_RISE
    return None


def iso_week(value: date) -> tuple[int, int]:
    calendar = value.isocalendar()
    return calendar[0], calendar[1]


def dedup_key(
    user_id: UUID | str,
    product_id: UUID | str,
    alert_type: str,
    observed_on: date,
) -> str:
    """Chave natural do §5.3.4, com o titular incluido (ver docstring).

    Formato estavel e legivel: `<user>:<produto>:<tipo>:<ano>-W<semana>`.
    A semana vem da observacao, nao do processamento.
    """
    year, week = iso_week(observed_on)
    return f"{user_id}:{product_id}:{alert_type}:{year}-W{week:02d}"


def is_notifiable(movement: Movement) -> bool:
    """As tres condicoes do dado, antes de qualquer regra de silencio."""
    if movement.var_pct is None:
        return False
    if movement.gap_days is None or movement.gap_days > MAX_GAP_DAYS:
        return False
    if movement.samples_30d < MIN_SAMPLES_TO_NOTIFY:
        return False
    return abs(Decimal(movement.var_pct)) >= THRESHOLD_PCT


def plan(
    movements: Sequence[Movement],
    *,
    user_id: UUID | str,
    now: datetime,
    recent_alerts: Iterable[tuple] = (),
) -> Evaluation:
    """Decide quais movimentos viram alerta, sem tocar no banco.

    `recent_alerts` e o que ja saiu, como `(product_id, alert_type, created_at)`
    ou `(dedup_key, product_id, alert_type, created_at)`. A ordem de
    `movements` importa apenas para o digest diario: o candidato mais recente
    fica com a vaga do dia; os demais entram em `deferred`.
    """
    recent: list[tuple[str | None, str, str, datetime]] = []
    for item in recent_alerts:
        if len(item) == 4:
            key, product_id, alert_type, created_at = item
            recent.append((str(key) if key is not None else None,
                           str(product_id), alert_type, created_at))
        else:
            product_id, alert_type, created_at = item
            recent.append((None, str(product_id), alert_type, created_at))

    planned: list[PlannedAlert] = []
    deferred: list[PlannedAlert] = []
    considered = 0
    today = now.date()
    pair_cutoff = now - timedelta(days=PAIR_SILENCE_DAYS)

    for movement in sorted(movements, key=lambda m: (m.ref_date, m.product_name), reverse=True):
        alert_type = classify(movement.var_pct)
        if alert_type is None or not is_notifiable(movement):
            continue
        considered += 1

        key = dedup_key(user_id, movement.product_id, alert_type, movement.ref_date)
        candidate = PlannedAlert(
            user_id=UUID(str(user_id)),
            movement=movement,
            alert_type=alert_type,
            dedup_key=key,
        )

        # 1. Ja existe alerta com esta chave (reprocessamento da mesma semana).
        if any(existing_key == key for existing_key, _pid, _t, _at in recent):
            continue

        # 2. Silencio por par: mesmo produto e tipo nos ultimos 7 dias.
        if any(
            product_id == str(movement.product_id)
            and existing_type == alert_type
            and created_at >= pair_cutoff
            for _key, product_id, existing_type, created_at in recent
        ):
            continue

        # 3. Digest: 1 alerta por titular por dia. O mais recente ocupa a vaga.
        already_today = any(created_at.date() == today for _k, _pid, _t, created_at in recent)
        if already_today or planned:
            deferred.append(candidate)
            continue

        planned.append(candidate)

    return Evaluation(planned=tuple(planned), deferred=tuple(deferred), considered=considered)


def message_for(alert: PlannedAlert) -> str:
    """Texto do badge in-app. Sem emoji e sem promessa: e um registro."""
    movement = alert.movement
    direction = "caiu" if alert.alert_type == ALERT_DROP else "subiu"
    return (
        f"{movement.product_name} {direction} "
        f"{abs(Decimal(movement.var_pct)):.2f}% em {movement.store_name} "
        f"desde {movement.prev_date:%d/%m/%Y}"
    )


# ---------------------------------------------------------------------------
# Acesso ao banco -- mesmas convencoes de services/matcher.py e consolidation.py:
# a conexao vem de fora, o modulo nao le .env e nao abre conexao sozinho.
# ---------------------------------------------------------------------------

MOVEMENTS_SQL = """
WITH anchor AS (
    SELECT coalesce(%(as_of)s::date, max(ref_date)) AS as_of
      FROM price_refs
     WHERE user_id = %(user_id)s
)
SELECT
    m.price_ref_id,
    m.product_id,
    p.name AS product_name,
    m.store_id,
    s.name AS store_name,
    m.ref_date,
    m.prev_date,
    m.base_price,
    m.prev_price,
    m.gap_days,
    m.var_pct,
    m.samples_30d
FROM v_price_movements m
CROSS JOIN anchor a
JOIN products p ON p.id = m.product_id
JOIN stores   s ON s.id = m.store_id
WHERE m.user_id = %(user_id)s
  AND m.valid_movement
  AND m.var_pct IS NOT NULL
  AND m.samples_30d >= %(min_samples)s
  AND abs(m.var_pct) >= %(threshold)s
  AND m.ref_date > a.as_of - %(max_age)s::integer
  AND m.ref_date <= a.as_of
ORDER BY m.ref_date DESC, p.name
"""

RECENT_ALERTS_SQL = """
SELECT dedup_key, product_id, alert_type, created_at
  FROM price_alerts
 WHERE user_id = %(user_id)s
   AND created_at >= %(now)s - %(window)s::interval
 ORDER BY created_at DESC
"""

INSERT_ALERT_SQL = """
INSERT INTO price_alerts
    (user_id, product_id, price_ref_id, alert_type, var_pct, message,
     channel, dedup_key, created_at, delivered_at)
VALUES
    (%(user_id)s, %(product_id)s, %(price_ref_id)s, %(alert_type)s, %(var_pct)s,
     %(message)s, %(channel)s, %(dedup_key)s, %(now)s, %(now)s)
ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL DO NOTHING
RETURNING id
"""


def fetch_movements(conn, user_id: UUID | str, as_of: date | None = None) -> list[Movement]:
    """Movimentos que passam nas tres condicoes de dado do §2.2/§5.3.3/§6.1."""
    with conn.cursor() as cur:
        cur.execute(
            MOVEMENTS_SQL,
            {
                "as_of": as_of,
                "user_id": str(user_id),
                "min_samples": MIN_SAMPLES_TO_NOTIFY,
                "threshold": THRESHOLD_PCT,
                "max_age": MOVEMENT_MAX_AGE_DAYS,
            },
        )
        rows = cur.fetchall()
    return [
        Movement(
            price_ref_id=row[0],
            product_id=row[1],
            product_name=row[2],
            store_id=row[3],
            store_name=row[4],
            ref_date=row[5],
            prev_date=row[6],
            base_price=row[7],
            prev_price=row[8],
            gap_days=row[9],
            var_pct=row[10],
            samples_30d=row[11],
        )
        for row in rows
    ]


def fetch_recent_alerts(conn, user_id: UUID | str, now: datetime) -> list[tuple]:
    """Alertas do titular nos ultimos 7 dias -- a memoria do silencio."""
    with conn.cursor() as cur:
        cur.execute(
            RECENT_ALERTS_SQL,
            {
                "user_id": str(user_id),
                "now": now,
                "window": f"{PAIR_SILENCE_DAYS} days",
            },
        )
        return [(r[0], r[1], r[2], r[3]) for r in cur.fetchall()]


def insert_alert(conn, alert: PlannedAlert, now: datetime) -> UUID | None:
    """Grava um alerta. Devolve o id, ou None se a chave ja existia.

    O ON CONFLICT e o arbitro da deduplicacao -- o mesmo padrao que fechou as
    corridas de ING-08 e ITEM 3b. Duas execucoes concorrentes nao produzem dois
    alertas: a segunda nao recebe linha nenhuma.
    """
    movement = alert.movement
    with conn.cursor() as cur:
        cur.execute(
            INSERT_ALERT_SQL,
            {
                "user_id": str(alert.user_id),
                "product_id": str(movement.product_id),
                "price_ref_id": str(movement.price_ref_id),
                "alert_type": alert.alert_type,
                "var_pct": movement.var_pct,
                "message": message_for(alert),
                "channel": alert.channel,
                "dedup_key": alert.dedup_key,
                "now": now,
            },
        )
        row = cur.fetchone()
    return row[0] if row else None


def raise_alerts(
    conn,
    user_id: UUID | str,
    *,
    as_of: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
    commit: bool = True,
) -> dict:
    """Avalia e (fora de dry-run) grava os alertas de um titular."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    movements = fetch_movements(conn, user_id, as_of=as_of)
    evaluation = plan(
        movements,
        user_id=user_id,
        now=now,
        recent_alerts=fetch_recent_alerts(conn, user_id, now),
    )

    inserted: list[UUID] = []
    if not dry_run:
        for alert in evaluation.planned:
            alert_id = insert_alert(conn, alert, now)
            if alert_id is not None:
                inserted.append(alert_id)
        if commit:
            conn.commit()
        else:
            conn.rollback()

    return {
        "user_id": str(user_id),
        "candidates": len(movements),
        "considered": evaluation.considered,
        "planned": [a.dedup_key for a in evaluation.planned],
        "deferred": [a.dedup_key for a in evaluation.deferred],
        "inserted": [str(i) for i in inserted],
        "dry_run": dry_run,
    }


def raise_all(
    conn,
    *,
    as_of: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> list[dict]:
    """Roda a avaliacao para todos os titulares com observacao de preco."""
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT user_id FROM price_refs ORDER BY user_id")
        users = [row[0] for row in cur.fetchall()]
    return [
        raise_alerts(conn, user_id, as_of=as_of, now=now, dry_run=dry_run)
        for user_id in users
    ]
