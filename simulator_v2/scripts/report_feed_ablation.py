"""Summarize the fixed-state feed experiment and paired driver uncertainty."""
from collections import defaultdict
import random

from common import OUT, rows, write

names={
    'historical_feed':'Исторические снимки и часы',
    'historical_feed_recorded_closures':'Те же снимки, удаляются зафиксированные закрытия',
    'generated_fixed_clock':'Генерация ленты, исторические часы',
    'generated_own_clock':'Генерация ленты и часы v2',
}
contrasts=(
 ('historical_feed','observed_bids','Таймер ставки на фактической ленте минус наблюдаемые ставки'),
 ('historical_feed_recorded_closures','historical_feed','Дополнительное удаление по зарегистрированным закрытиям'),
 ('generated_fixed_clock','historical_feed','Замена состава ленты при общем расписании'),
 ('generated_own_clock','generated_fixed_clock','Замена расписания при той же модели ленты'),
 ('generated_own_clock','observed_bids','Обе подстановки минус наблюдаемые ставки'),
)
data=defaultdict(dict)
for r in rows(OUT/'feed_ablation.csv'):
    data[r['split']][(r['shift'],r['seed'],r['variant'])]=r


def ci(driver_groups):
    rng=random.Random(2458)
    trials=[]
    for _ in range(2000):
        c=rng.choices(driver_groups,k=len(driver_groups))
        trials.append(sum(x for n,x in c)/sum(n for n,x in c))
    trials.sort()
    return trials[49],trials[1949]


def summary(split):
    d=data[split]
    specs=sorted({(s,seed) for s,seed,_ in d})
    count=len(specs)
    shifts=len({s for s,_ in specs})
    out=[]
    expected={}
    for key,label in names.items():
        rs=[d[s,seed,key] for s,seed in specs]
        seconds=sum(int(r['seconds']) for r in rs)
        observed=sum(int(r['observed_bids']) for r in rs)/count
        all_bids=sum(int(r['all_feed_bids']) for r in rs)/count
        rate=sum(float(r['expected_bids']) for r in rs)/count
        expected[key]=rate
        out.append(dict(split=split,row=key,n_shifts=shifts,scenarios=count,
                        observed_bids=observed,all_observed_bids=all_bids,expected_bids=rate,
                        offer_mean=sum(float(r['offer_seconds']) for r in rs)/seconds,
                        empty_share=sum(float(r['empty_seconds']) for r in rs)/seconds,
                        pair_difference='',low95='',high95=''))
    for model,base,label in contrasts:
        driver_groups=defaultdict(lambda:[0,0.])
        for s,seed in specs:
            r=d[s,seed,model]
            baseline=float(r['observed_bids']) if base=='observed_bids' else float(d[s,seed,base]['expected_bids'])
            g=driver_groups[r['driver']]
            g[0]+=1
            g[1]+=float(r['expected_bids'])-baseline
        low,high=ci(list(driver_groups.values()))
        out.append(dict(split=split,row=f'{model} - {base}',n_shifts=shifts,scenarios=count,
                        observed_bids=observed,all_observed_bids=all_bids,expected_bids='',offer_mean='',empty_share='',
                        pair_difference=sum(x for n,x in driver_groups.values())/count,low95=low,high95=high))
    return out


table=[r for split in ('validation','test') for r in summary(split)]
write(OUT/'feed_ablation_summary.csv',table)
test={r['row']:r for r in table if r['split']=='test'}


def number(x):
    return format(x,'.2f').replace('.',',')


body=['# Контрольный прогон ленты','',
      'Для всех вариантов фиксированы исторические свободные интервалы, зона и радиус поиска. Использованы 339 валидационных и 643 тестовые смены, три seed. Снимки взяты с исходным разрешением времени, без прореживания до 15 секунд. Для снимков с одинаковой секундой применяется последняя запись. Наблюдаемые выигрыши и завершения задают занятость. Для всех вариантов одинаково исключаются уже сделанные исторические ставки на заказ. При возобновлении поиска или смене зоны либо радиуса начинается новый интервал.',
      '', 'В каждой секунде интегрируется текущая обученная интенсивность попыток v2. Результат — ожидаемое число ставок, без отправки контрфактической заявки, выигрыша и изменения будущих состояний. Это позволяет отделить влияние входной ленты и расписания от обратной связи собственной траектории. Вероятности ставок, закрытий и состав модели в ходе диагностики не переоценивались. Ориентир по исходным ставкам из ленты ограничен зафиксированными свободными интервалами и тем же сценарием старта.',
      '',f"История содержит **{number(test['historical_feed']['observed_bids'])}** ставки из ленты за смену на этих свободных интервалах и **{number(test['historical_feed']['all_observed_bids'])}** ставки из ленты за всю исходную смену.",
      '', '| Тестовый вариант | Ожидаемые ставки за смену | Заказов в среднем по секундам поиска | Время без заказов |','|---|---:|---:|---:|']
for key,label in names.items():
    r=test[key]
    body.append(f"| {label} | {number(r['expected_bids'])} | {number(r['offer_mean'])} | {number(100*r['empty_share'])}% |")
body+=['','| Парная разница | Ставок за смену | 95% ДИ |','|---|---:|---:|']
for model,base,label in contrasts:
    r=test[f'{model} - {base}']
    body.append(f"| {label} | {number(r['pair_difference'])} | [{number(r['low95'])}; {number(r['high95'])}] |")
body+=['','Доверительные интервалы рассчитаны по 2 000 перевыборкам водителей со всеми их сменами и seed. Историческая лента между снимками может включать уже неактуальные предложения, поэтому приведён отдельный вариант с зарегистрированными закрытиями. Отсутствие зарегистрированного закрытия не гарантирует доступность. Ставки или паузы, не отражённые журналом, ограничивают восстановление свободного времени.',
       '', '[Результаты по каждому периоду](feed_ablation_summary.csv) · [Парные наблюдения](feed_ablation.csv) · [Скрипт](scripts/feed_ablation.py)']
(OUT/'feed_ablation.md').write_text('\n'.join(body)+'\n')
print('\n'.join(body[6:]))
