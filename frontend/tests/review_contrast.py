"""Contraste dos pares que a Tela 4 usa, medido — não estimado.

Serve para justificar, com número, por que a tela não usa os badges preenchidos
do design system (branco sobre `--color-attention` / `--color-success`) e adota
as variantes claras com texto escuro, e para deixar a medição reprodutível.

Uso: python3 frontend/tests/review_contrast.py
"""
from __future__ import annotations

from pathlib import Path

TOKENS = Path(__file__).resolve().parents[2] / "design_system" / "tokens.css"


def luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def ratio(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


PAIRS = [
    ("design system: branco sobre attention (badge preenchido)", "#ffffff", "#f2a918"),
    ("design system: branco sobre success (badge preenchido)", "#ffffff", "#31a24c"),
    ("revisão: ink-deep sobre attention-soft", "#0a1317", "#fff8e1"),
    ("revisão: ink-deep sobre success-soft", "#0a1317", "#e8f5e9"),
    ("revisão: ink-deep sobre critical-soft", "#0a1317", "#ffebee"),
    ("revisão: ink-deep sobre surface-soft", "#0a1317", "#f1f4f7"),
    ("revisão: charcoal sobre canvas", "#444950", "#ffffff"),
    ("revisão: steel sobre canvas", "#5d6c7b", "#ffffff"),
    ("revisão: branco sobre primary (botão)", "#ffffff", "#0064e0"),
]


def main() -> int:
    assert TOKENS.exists(), TOKENS
    print(f"{'par':58s} {'razão':>7s}  AA(4.5)  AA-grande(3.0)")
    for label, fg, bg in PAIRS:
        value = ratio(fg, bg)
        print(f"{label:58s} {value:7.2f}  {'PASS' if value >= 4.5 else 'FAIL':7s}  {'PASS' if value >= 3.0 else 'FAIL'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
