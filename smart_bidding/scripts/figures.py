"""Draw figures from the persisted forecast and sensitivity tables."""
import csv
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def read(name):
    with (root / name).open() as f:
        return list(csv.DictReader(f))


def draw(name, title, points, bounds, y_label, x_label):
    xlo, xhi, ylo, yhi = bounds
    colors = ["#21504c", "#b54420", "#3c4f89", "#816218"]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="880" height="444" viewBox="0 0 880 444">',
             '<rect width="880" height="444" fill="white"/>',
             '<g font-family="sans-serif" fill="#222">',
             f'<text x="42" y="37" font-size="22">{title}</text>',
             f'<text x="105" y="73" font-size="13">{y_label}</text>',
             f'<text x="455" y="402" text-anchor="middle" font-size="13">{x_label}</text>']

    def x_pixel(x):
        return 105 + 710*(x-xlo)/(xhi-xlo)

    def y_pixel(y):
        return 345 - 256*(y-ylo)/(yhi-ylo)

    for i in range(5):
        label = ylo + (yhi-ylo)*i/4
        y = y_pixel(label)
        parts += [f'<path d="M105 {y} H815" stroke="#dadfe4"/>',
                  f'<text x="94" y="{y+5}" text-anchor="end" font-size="12">{label:g}</text>']
    for index, (label, series) in enumerate(points.items()):
        color = colors[index]
        vertices = ' '.join(f'{x_pixel(x):.1f},{y_pixel(y):.1f}' for x, y in series)
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="3" points="{vertices}"/>')
        for x, y in series:
            parts.append(f'<circle cx="{x_pixel(x)}" cy="{y_pixel(y)}" r="4" fill="{color}"/>')
        parts.append(f'<text x="{105+index*230}" y="429" fill="{color}" font-size="12">{label}</text>')
    pts = list(next(iter(points.values())))
    for i, (x, _) in enumerate(pts):
        if name == "price_response":
            tick = f"{x:g}%"
        else:
            tick = ("Плоский", "Умеренный", "Крутой", "Данные")[i]
        parts.append(f'<text x="{x_pixel(x)}" y="369" text-anchor="middle" font-size="12">{tick}</text>')
    parts.append('</g></svg>\n')
    (root / "figures" / f"{name}.svg").write_text("\n".join(parts))


curves = read("price_response_curves.csv")
segments = {"all": "Все", "channel:feed": "Лента", "channel:notification": "Уведомления"}
draw("price_response", "Прогноз выигрыша в исторических контекстах",
     {label: [(float(r["markup"])*100, float(r["p_win"])*100)
              for r in curves if r["segment"] == key] for key, label in segments.items()},
     (0, 30, 0, 100), "Вероятность, %", "Номинальная надбавка до округления")
results = {(r["policy"], r["scenario"]): float(r["gain_margin_vs_b1"])
           for r in read("sensitivity_analysis.csv")}
scenarios = ("flat", "moderate", "steep", "observational")
draw("strategy_sensitivity", "Модельная маржа на одном контексте заказа",
     {label: [(i, results[key, scenario]) for i, scenario in enumerate(scenarios)]
      for key, label in {"B3": "+10% в исследовании", "B5": "Макс. маржа", "B8": "Макс. маржа/ч с фильтром"}.items()},
     (0, 3, -30, 50), "Разница с ценой пассажира, ₽", "Предположение о реакции на надбавку")
