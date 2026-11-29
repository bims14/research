"""Compare three shortlists on historical snapshots before completed feed bids."""
from bisect import bisect_left
from collections import Counter, defaultdict
from functools import lru_cache
import csv
import json
import os
from pathlib import Path
from statistics import mean, median
import random
import shutil
import sqlite3
import subprocess

OUT = Path(__file__).resolve().parent
V2 = OUT.parent/'simulator_v2'
METHODS = {
    'nearest':'Ближайшая подача', 'price':'Самая высокая цена', 'revenue':'Выручка за минуту по всей ленте',
    'hybrid':'Три ближайшие подачи, порядок по выручке за минуту',
}


def examples(c, *, completed_only=True, split=None):
    @lru_cache(maxsize=60000)
    def order(oid):
        return c.execute('SELECT created_ts,passenger_price,trip_duration_s FROM orders WHERE order_id=?',(oid,)).fetchone()

    with (V2/'paired_replay.csv').open() as source:
        seen = set()
        for row in csv.DictReader(source):
            sid = int(row['shift'])
            if row['side']!='historical' or sid in seen or (split is not None and row['split']!=split):
                continue
            seen.add(sid)
            bids = list(c.execute("""
                SELECT bid_id,order_id,bid_ts,bid_price FROM bid_features
                WHERE shift_id=? AND source='feed' AND in_shift=1
                  AND (?=0 OR (completed=1 AND done_ts<=shift_end))
                ORDER BY bid_ts,bid_id
            """,(sid, int(completed_only))))
            if not bids:
                continue
            frames = [(t,ids,ds) for t,ids,ds in c.execute(
                'SELECT t,ids,pickups FROM feed WHERE shift_id=? ORDER BY t,rowid',(sid,))]
            times = [frame[0] for frame in frames]
            for bid_id,target,t,fare in bids:
                record = dict(split=row['split'],shift=sid,driver=int(row['driver']),bid=bid_id,target=str(target),historical_fare=fare)
                j = bisect_left(times,t)-1
                if j<0:
                    yield dict(**record,status='no_prior_frame')
                    continue
                framed_at,ids,ds = frames[j]
                if not ids or not ds:
                    yield dict(**record,status='target_absent',age_s=t-framed_at)
                    continue
                book = {}
                for oid,pickup in zip(map(int,ids.split(';')),map(int,ds.split(';'))):
                    values = order(oid)
                    if values and pickup>=0:
                        created,price,duration = values
                        if created<=framed_at and price>0 and duration>0:
                            book.setdefault(oid,(str(oid),price,duration,pickup))
                if target not in book:
                    yield dict(**record,status='target_absent',age_s=t-framed_at)
                    continue
                yield dict(**record,status='linked',age_s=t-framed_at,candidates=len(book),orders=list(book.values()))


def node_executable():
    node = os.environ.get('NODE_BIN') or shutil.which('node')
    if node:
        return node
    found = sorted(Path.home().glob('.vscode-server/bin/*/node'))
    if found:
        return str(found[-1])
    raise FileNotFoundError('Укажите NODE_BIN для Node.js 24')


def write_csv(name, data, columns=None):
    with (OUT/name).open('w',newline='') as f:
        w = csv.DictWriter(f,columns or list(data[0]))
        w.writeheader()
        w.writerows(data)


def bootstrap(rows,other):
    drivers = defaultdict(Counter)
    for r in rows:
        d = drivers[r['driver']]
        d['n']+=1
        d['diff']+=bool(r['revenue_rank'])-bool(r[other+'_rank'])
    groups = [drivers[k] for k in sorted(drivers)]
    rng = random.Random(941)
    estimates = []
    for _ in range(2500):
        chosen = rng.choices(groups,k=len(groups))
        estimates.append(sum(c['diff'] for c in chosen)/sum(c['n'] for c in chosen))
    estimates.sort()
    return estimates[62],estimates[2437]


def demo_metrics(rows):
    sample = [r for r in rows if r['candidates']>3]
    n = len(sample)
    list_lengths = [r['candidates'] for r in sample]
    fare = sum(r['historical_fare'] for r in sample)
    captures = {name: sum(bool(r[name+'_rank']) for r in sample) for name in METHODS}
    captured_fare = {name: sum(r['historical_fare'] for r in sample if r[name+'_rank']) for name in METHODS}
    first_rates = {name: [r[name+'_first_rate'] for r in sample] for name in METHODS}
    pickups = {name: [r[name+'_first_pickup_m'] for r in sample] for name in METHODS}
    rate_improves = sum(b>a+1e-9 for a,b in zip(first_rates['nearest'],first_rates['hybrid']))
    assert all(b+1e-9>=a for a,b in zip(first_rates['nearest'],first_rates['hybrid']))
    assert all(b>=a for a,b in zip(pickups['nearest'],pickups['hybrid']))
    assert captures['nearest']==captures['hybrid']

    def percent(x):
        return f'{100*x:.1f}%'.replace('.',',')
    def decimal(x):
        return f'{x:.2f}'.replace('.',',')

    table = [
        ('Медиана заказов в списке', str(median(list_lengths)), '3', '3', '3', '3'),
        ('Историческая поездка входит в список', f'{n}/{n}', f'{captures["nearest"]}/{n}',
         f'{captures["price"]}/{n}', f'{captures["revenue"]}/{n}', f'{captures["hybrid"]}/{n}'),
        ('Доля выручки от исторических поездок в списке', '100%',
         *(percent(captured_fare[name]/fare) for name in METHODS)),
        ('Историческая поездка на первом месте', '—',
         *(percent(sum(r[name+'_rank']==1 for r in sample)/n) for name in METHODS)),
        ('Средняя оценка первой карточки, ₽/мин', '—',
         *(decimal(mean(first_rates[name])) for name in METHODS)),
        ('Средняя подача к первой карточке, км', '—',
         *(decimal(mean(pickups[name])/1000) for name in METHODS)),
    ]
    write_csv('demo_metrics.csv',[dict(metric=metric,full_feed=full,nearest=nearest,price=price,
                    revenue=revenue,hybrid=hybrid,snapshots=n)
              for metric,full,nearest,price,revenue,hybrid in table])
    text = ['# Сравнение подборок для демо', '',
        f'Одинаковые **{n}** исторических снимков с четырьмя и более заказами. Снимки предшествуют ставкам, по которым водители завершили поездки. Полная лента доступна из подборки.',
        '', '| Метрика | Полная лента | Три ближайших | Три самых дорогих | Три лучших по ₽/мин среди всех | Подборка Drivee Lab |',
        '|---|---:|---:|---:|---:|---:|']
    text.extend('| ' + ' | '.join(row) + ' |' for row in table)
    text += ['',
        f'Подборка сокращает медианный размер списка с **{median(list_lengths):g} до 3**. По среднему количеству доступных карточек сокращение составляет **{percent(1-3/mean(list_lengths))}**. Это размер списка для быстрого выбора. Время просмотра и количество действий водителей не наблюдались.',
        '', f'Порядок внутри ближайшей тройки повышает расчётную оценку первой карточки в **{rate_improves} из {n} снимков ({percent(rate_improves/n)})**. Эта метрика описывает результат сортировки по той же формуле. Подача к первой карточке при этом в среднем длиннее. Состав тройки совпадает с тремя ближайшими.',
        '', 'Сумма исторической выручки относится к уже завершённым поездкам, попавшим в выдачу. Сравнение не оценивает, сколько водитель заработает, если будет действовать по подсказкам.',
        '', '[Таблица для презентации](demo_metrics.csv) · [Парные данные](paired.csv) · [Методика](report.md)']
    (OUT/'demo_metrics.md').write_text('\n'.join(text)+'\n')
    return text


def report(results):
    by_split = defaultdict(list)
    for r in results:
        by_split[r['split']].append(r)
    rows = []
    for split,total in sorted(by_split.items()):
        linked = [r for r in total if r['status']=='linked']
        n = len(linked)
        with_alternatives = [r for r in linked if r['candidates']>3]
        subtotal = sum(r['historical_fare'] for r in with_alternatives)
        for policy in METHODS:
            m = policy+'_rank'
            rows.append(dict(split=split,policy=policy,completed_bids=len(total),prior_frame=sum(r['status']!='no_prior_frame' for r in total),
                linked=n,linked_drivers=len({r['driver'] for r in linked}),
                linked_with_more_than_three=len(with_alternatives),
                hit_at_1=sum(r[m]==1 for r in linked)/n,hit_at_3=sum(bool(r[m]) for r in linked)/n,
                hit_at_3_when_gt3=sum(bool(r[m]) for r in with_alternatives)/len(with_alternatives),
                historical_fare_when_gt3=subtotal,
                fare_of_trips_in_top_3_when_gt3=sum(r['historical_fare'] for r in with_alternatives if r[m])))
    write_csv('metrics.csv',rows)
    write_csv('paired.csv',results,['split','shift','driver','bid','target','historical_fare','status','age_s','candidates',
                                   'nearest_rank','price_rank','revenue_rank','hybrid_rank','original_rank',
                                   'scan_until_target_with_shortlist',
                                   *(f'{name}_first_{field}' for name in METHODS for field in ('rate','pickup_m'))])
    test = [r for r in by_split['test'] if r['status']=='linked']
    stats = {r['policy']:r for r in rows if r['split']=='test'}
    header = stats['revenue']
    def percent(x):
        return f'{100*x:.1f}'.replace('.',',')+'%'
    text = ['# Проверка подборки заказов', '',
        f"На 643 тестовых сменах найдено **{header['completed_bids']}** завершившихся ставок из ленты. В последнем строго предшествующем снимке выбранный заказ и пригодные признаки найдены для **{header['linked']}** ставок у **{header['linked_drivers']}** водителей. Полнота разметки **{percent(header['linked']/header['completed_bids'])}**.",
        '', '| Ранжирование | Историческая поездка на первом месте | Историческая поездка в топ-3 |',
        '|---|---:|---:|']
    for key,label in METHODS.items():
        r = stats[key]
        text.append(f"| {label} | {percent(r['hit_at_1'])} | {percent(r['hit_at_3'])} |")
    text += ['', 'Для скоринга взяты цена пассажира и заявленное время поездки из исходного заказа, расстояние подачи из снимка, оценка скорости подачи 25 км/ч и минимум 60 с на цикл. Исход завершения используется только для проверки попадания в выдачу. Расчёт топ-3 вызывает ту же функцию TypeScript, которая рисует подборку в песочнице.',
        '', f"В **{header['linked_with_more_than_three']}** случаях лента содержала больше трёх кандидатов. В этой подвыборке суммарная выручка по наблюдавшимся завершённым поездкам составила **{header['historical_fare_when_gt3']:,.0f} ₽**.".replace(',', ' '),
        '', '| Ранжирование | Попадание в топ-3 при ленте больше трёх заказов | Доля исторической выручки по поездкам в топ-3 |',
        '|---|---:|---:|']
    for key,label in METHODS.items():
        r = stats[key]
        text.append(f"| {label} | {percent(r['hit_at_3_when_gt3'])} | {percent(r['fare_of_trips_in_top_3_when_gt3']/r['historical_fare_when_gt3'])} |")
    text += ['', 'Доля выручки показывает, какая часть уже полученных денег приходится на поездки, представленные в подборке. В расчёте нет реакции водителя на рекомендации, выбора замен и эффекта для выручки за смену.',
             '', '| Разница в топ-3 | Разница, п. п. | 95% ДИ по водителям, п. п. |','|---|---:|---:|']
    for other in ('nearest','price'):
        low,high=bootstrap(test,other)
        delta=stats['revenue']['hit_at_3']-stats[other]['hit_at_3']
        text.append(f'| Выручка за минуту минус «{METHODS[other]}» | {100*delta:+.1f} | [{100*low:+.1f}; {100*high:+.1f}] |')
    assert all(bool(r['nearest_rank'])==bool(r['hybrid_rank']) for r in test)
    text += ['', 'В песочнице показаны три ближайшие подачи, прошедшие фильтры водителя. Внутри этой тройки заказы отсортированы по выручке за минуту. Состав совпадает с вариантом ближайшей подачи, а порядок может отличаться.',
        '', 'Бутстреп перевыбирает водителей со всеми их ставками 2 500 раз. Метрика описывает сохранение исторически выбранных и завершённых поездок в подборке. Она не измеряет контрфактическую выручку и не доказывает снижение нагрузки. Фактический маршрут, доступность между снимком и ставкой и выигрыши по альтернативным заказам неизвестны.',
        '', '[Метрики по периодам](metrics.csv) · [Парные результаты](paired.csv)',
        '', '## Воспроизведение', '',
        'Из корня рабочей папки выполните `python3 research/order_shortlist/evaluate.py`. Нужны Node.js 24 и SQLite из завершённого прогона `research/simulator_v2/scripts/run.sh`. Путь к Node можно задать переменной `NODE_BIN`. Исходные данные и прогоны v2 скрипт читает без записи.']
    (OUT/'report.md').write_text('\n'.join(text)+'\n')
    print('\n'.join(demo_metrics(test)))


def ranked_examples(c, jsonl, *, completed_only=True, split=None):
    with jsonl.open('w') as output:
        with subprocess.Popen([node_executable(),str(OUT/'rank.mjs')],stdin=subprocess.PIPE,
                              stdout=output,text=True) as worker:
            for row in examples(c, completed_only=completed_only, split=split):
                worker.stdin.write(json.dumps(row,separators=(',',':'))+'\n')
            worker.stdin.close()
            if worker.wait():
                raise RuntimeError('TypeScript ranking failed')
    with jsonl.open() as f:
        return [json.loads(line) for line in f]


def main():
    work=Path(os.environ.get('V2_WORK','/tmp/drivee-v2'))
    with sqlite3.connect(work/'analysis.sqlite') as c:
        report(ranked_examples(c, work/'shortlist_results.jsonl'))


if __name__=='__main__':
    main()
