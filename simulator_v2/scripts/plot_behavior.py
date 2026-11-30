"""Plot two controlled examples of the v2 driver policy from its formulas."""
import csv
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
with (ROOT / "parameter_estimates.csv").open(newline="", encoding="utf-8") as file:
    pickup_beta = next(
        float(row["estimate"])
        for row in csv.DictReader(file)
        if row["component"] == "choice_logit" and row["parameter"] == "pickup_km"
    )

WIDTH, HEIGHT = 405, 212
COLORS = ("#126b62", "#424aa5", "#a44517")


def panel(left, title, x_max, ticks, x_label, lines, marker=None):
    top, bottom = 110, 110 + HEIGHT
    elements = [
        f'<text x="{left}" y="62" font-size="19" font-weight="600">{title}</text>',
        f'<text x="{left}" y="87" font-size="13">Вероятность, %</text>',
    ]
    for percentage in range(0, 101, 25):
        y = bottom - HEIGHT * percentage / 100
        elements.extend((
            f'<path d="M{left} {y}h{WIDTH}" stroke="#dce4e8"/>',
            f'<text x="{left - 10}" y="{y + 4}" text-anchor="end">{percentage}</text>',
        ))
    for tick in ticks:
        x = left + WIDTH * tick / x_max
        elements.append(f'<text x="{x}" y="{bottom + 22}" text-anchor="middle">{tick}</text>')
    elements.append(
        f'<text x="{left + WIDTH / 2}" y="{bottom + 47}" text-anchor="middle">{x_label}</text>'
    )

    for probability, color in lines:
        points = []
        for index in range(201):
            value = x_max * index / 200
            x = left + WIDTH * value / x_max
            y = bottom - HEIGHT * probability(value)
            points.append(f"{x:.2f},{y:.2f}")
        elements.append(
            f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="3"/>'
        )
    if marker is not None:
        value, probability = marker
        x = left + WIDTH * value / x_max
        y = bottom - HEIGHT * probability
        elements.extend((
            f'<circle cx="{x}" cy="{y}" r="5" fill="{COLORS[0]}" stroke="#fff" stroke-width="2"/>',
            f'<text x="{x + 12}" y="{y + 16}" fill="{COLORS[0]}">≈ {probability:.0%}</text>',
        ))
    return elements


def arrival_probability(seconds_per_bid):
    return lambda seconds: -math.expm1(-seconds / seconds_per_bid)


def closer_probability(difference_km):
    return 1 / (1 + math.exp(pickup_beta * difference_km))


svg = [
    '<svg xmlns="http://www.w3.org/2000/svg" width="1030" height="475" viewBox="0 0 1030 475">',
    '<title>Два примера работы поведенческой модели v2</title>',
    '<rect width="100%" height="100%" fill="white"/>',
    '<g fill="#183044" font-family="system-ui,sans-serif" font-size="13">',
    '<text x="63" y="30" font-size="15">Расчёт по формулам v2 при заданных условиях</text>',
    *panel(63, "Успеет ли водитель отправить ставку?", 120, range(0, 121, 30),
           "Время свободного поиска, с",
           [(arrival_probability(seconds), color) for seconds, color in zip((50, 100, 200), COLORS)]),
    *panel(558, "Выберет ли он заказ с меньшей подачей?", 3, range(4),
           "Разница в расстоянии до пассажира, км",
           [(closer_probability, COLORS[0])], marker=(1, closer_probability(1))),
]
for index, (seconds, color) in enumerate(zip((50, 100, 200), COLORS)):
    y = 393 + 22 * index
    svg.extend((
        f'<path d="M63 {y - 4}h24" stroke="{color}" stroke-width="3"/>',
        f'<text x="96" y="{y}">Пример частоты: 1 ставка в среднем за {seconds} с</text>',
    ))
svg.extend((
    '<text x="558" y="393">Два заказа с одинаковой ценой, возрастом и длительностью.</text>',
    '<text x="558" y="415">Водитель уже решил отправить ставку.</text>',
    '</g></svg>',
))
(ROOT / "figures" / "driver_behavior.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")
