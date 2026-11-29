"""Calculate retrospective workload and fare scenarios for complete test shifts."""
from collections import Counter, defaultdict
import csv
import os
from pathlib import Path
import sqlite3
from statistics import mean

from evaluate import OUT, V2, ranked_examples, write_csv


def cohort(c):
    shifts = {}
    with (V2/'paired_replay.csv').open() as f:
        for r in csv.DictReader(f):
            if r['split']=='test' and r['side']=='historical':
                shifts[int(r['shift'])] = dict(driver=int(r['driver']),historical_gross=float(r['gross']))
    for sid,row in shifts.items():
        fare,count = c.execute("""
            SELECT coalesce(sum(bid_price),0),count(*) FROM bid_features
            WHERE shift_id=? AND in_shift=1 AND completed=1 AND done_ts<=shift_end
        """,(sid,)).fetchone()
        assert abs(row['historical_gross']-fare)<1e-6,(sid,row['historical_gross'],fare)
        row['completed_rides']=count
    return shifts


def build_revenue(shifts):
    revenue = defaultdict(Counter)
    with (OUT/'paired.csv').open() as f:
        for r in csv.DictReader(f):
            if r['split']!='test':
                continue
            sid = int(r['shift'])
            kind = ('covered' if int(r['hybrid_rank']) else 'outside') if r['status']=='linked' else 'unknown'
            revenue[sid][kind]+=float(r['historical_fare'])
            revenue[sid]['feed_rides']+=1
    rows=[]
    for sid,shift in shifts.items():
        r=revenue[sid]
        full=shift['historical_gross']
        assert r['covered']+r['outside']+r['unknown']<=full+1e-6
        rows.append(dict(shift=sid,**shift,completed_feed_rides=r['feed_rides'],feed_in_top3=r['covered'],
                         feed_outside_top3=r['outside'],feed_no_usable_snapshot=r['unknown'],
                         strict_top3_known_only=full-r['outside']-r['unknown'],
                         strict_top3_unknown_included=full-r['outside'],
                         fallback_full_recovery=full))
    return rows


def build_time(ranked,shifts):
    tally=defaultdict(Counter)
    for r in ranked:
        t=tally[r['shift']]
        t['feed_bids']+=1
        if r['status']!='linked':
            continue
        n=r['candidates']
        assert 1<=r['original_rank']<=n and 1<=r['scan_until_target_with_shortlist']<=n
        t['linked']+=1
        t['fallbacks']+=r['hybrid_rank']==0
        t['all_cards']+=n
        # If the target lies outside the shortlist, review remaining cards once.
        t['triage_cards']+=min(3,n) if r['hybrid_rank'] else n
        t['original_scan_cards']+=r['original_rank']
        t['shortlist_scan_cards']+=r['scan_until_target_with_shortlist']
    keys=('feed_bids','linked','fallbacks','all_cards','triage_cards','original_scan_cards','shortlist_scan_cards')
    return [dict(shift=sid,**{k:tally[sid][k] for k in keys}) for sid in shifts]


def sensitivity(time):
    rows=[]
    count=len(time)
    for model,base,new in (('compare_full_lists','all_cards','triage_cards'),
                            ('scan_to_historical_choice','original_scan_cards','shortlist_scan_cards')):
        for sec in (.5,1,2):
            for opening in (0,2):
                total=sum((r[base]-r[new])*sec-r['fallbacks']*opening for r in time)
                rows.append(dict(model=model,seconds_per_card=sec,seconds_to_open_full_feed=opening,
                                 mean_seconds_saved_per_shift=total/count))
    return rows


def impact_report(revenue,time,sens):
    n=len(revenue)
    actual=sum(r['historical_gross'] for r in revenue)
    lost=sum(r['feed_outside_top3'] for r in revenue)
    unknown=sum(r['feed_no_usable_snapshot'] for r in revenue)
    historical_feeds=sum(r['completed_feed_rides'] for r in revenue)
    outside_shifts=sum(r['feed_outside_top3']>0 for r in revenue)
    means={k:mean(r[k] for r in revenue)
           for k in ('historical_gross','strict_top3_known_only','strict_top3_unknown_included')}
    attempts=sum(r['feed_bids'] for r in time)
    linked=sum(r['linked'] for r in time)
    fallbacks=sum(r['fallbacks'] for r in time)
    def fmt(x,digits=1):
        return f'{x:,.{digits}f}'.replace(',',' ').replace('.',',')
    lines=['# Время выбора и выручка за смену',
           '', f'Выборка — {n} тестовые смены Drivee 18–21 декабря 2025 года.',
           '', '## Время выбора',
           '', f'Для {linked} из {attempts} исторических ставок из ленты найден пригодный снимок, сделанный строго до ставки. Учтены как выигранные, так и проигранные ставки. В {fallbacks} случаях выбранный водителем заказ отсутствовал в тройке и в расчёте открывалась полная лента.',
           '', '| Сценарий просмотра | Среднее число карточек на найденную ставку в полной ленте | С подборкой и раскрытием ленты |',
           '|---|---:|---:|',
           f"| Сравниваем весь список, если в тройке нет нужного заказа | {fmt(sum(r['all_cards'] for r in time)/linked)} | {fmt(sum(r['triage_cards'] for r in time)/linked)} |",
           f"| Читаем по очереди до исторически выбранного заказа | {fmt(sum(r['original_scan_cards'] for r in time)/linked)} | {fmt(sum(r['shortlist_scan_cards'] for r in time)/linked)} |",
           '', 'Во втором сценарии исходный порядок берётся непосредственно из полей снимка. После открытия полной ленты повторный просмотр карточек из тройки не начисляется. Человек может смотреть карточки в ином порядке или вообще не открывать некоторые из них.',
           '', '| Допущение о скорости чтения | Сравнение всего списка, секунд на смену | Поиск до исторически выбранного заказа, секунд на смену |',
           '|---|---:|---:|']
    for sec in (.5,1,2):
        value={r['model']:r['mean_seconds_saved_per_shift'] for r in sens
               if r['seconds_per_card']==sec and r['seconds_to_open_full_feed']==2}
        lines.append(f"| {fmt(sec)} с на карточку и 2 с на раскрытие ленты | {fmt(value['compare_full_lists'])} | {fmt(value['scan_to_historical_choice'])} |")
    lines+=['','Плюс означает экономию, минус — дополнительное время. Секунды на карточку и открытие ленты заданы как сценарии. В журнале отсутствуют измерения времени чтения, просмотры без ставки и внимание на каждой карточке. Сумма относится к сопоставленным ставкам и поделена на все тестовые смены.',
            '', '## Выручка за всю смену',
            '', f'Историческая сумма **{fmt(actual,0)} ₽**, или **{fmt(means["historical_gross"],2)} ₽ за смену**. Среди завершённых поездок из ленты ({historical_feeds}) вне тройки оказалось **{fmt(lost,0)} ₽** исторической выручки в **{outside_shifts} сменах**. Ещё для **{fmt(unknown,0)} ₽** нельзя определить попадание в тройку.',
            '', '| Сценарий учёта исторических поездок | Средняя выручка за смену |',
            '|---|---:|',
            f'| Фактически в истории, все каналы | {fmt(means["historical_gross"],2)} ₽ |',
            f'| Только тройка, остальные каналы сохраняются, неизвестные включены | {fmt(means["strict_top3_unknown_included"],2)} ₽ |',
            f'| Только тройка, остальные каналы сохраняются, неизвестные исключены | {fmt(means["strict_top3_known_only"],2)} ₽ |',
            f'| Полная лента открыта и все прежние поездки восстановлены | {fmt(means["historical_gross"],2)} ₽ по определению |',
            '', f'Жёсткий отбор оставляет **{fmt(100*(actual-lost-unknown)/actual)}–{fmt(100*(actual-lost)/actual)}%** исторической выручки в этом расчёте. Это бухгалтерский пересчёт тех же завершённых поездок без замен. Сумма при полном восстановлении характеризует заданное условие. Фактический выбор, выигрыш альтернативной ставки, уход в другую зону и следующие заказы в сценарии не моделируются.',
            '', '## Что нужно для фактического измерения',
            '', 'Для времени дать водителям одинаковые задания в двух вариантах интерфейса и измерить интервал от первого просмотра списка до выбора, меняя порядок демонстрации. Для выручки провести сопоставимое испытание на целых сменах, сохраняя полный доступ к ленте и фиксируя длительность, выручку и переходы в неё. Симулятор v2 пока не прошёл критерий воспроизведения исторических смен.',
            '', '[Расчёт выручки по сменам](shift_revenue_scenarios.csv) · [Карточки по сменам](shift_choice_workload.csv) · [Секунды по допущениям](time_sensitivity.csv) · [Валидация симулятора](../simulator_v2/validation_report.md)',
            '', 'Из корня рабочей папки выполните `python3 research/order_shortlist/evaluate.py`, затем `python3 research/order_shortlist/shift_impact.py`.']
    text='\n'.join(lines)+'\n'
    (OUT/'shift_impact.md').write_text(text)
    print(text)


def main():
    work=Path(os.environ.get('V2_WORK','/tmp/drivee-v2'))
    with sqlite3.connect(work/'analysis.sqlite') as c:
        shifts=cohort(c)
        all_ranks=ranked_examples(c, work/'shortlist_all_bids.jsonl',completed_only=False,split='test')
    revenue=build_revenue(shifts)
    time=build_time(all_ranks,shifts)
    sens=sensitivity(time)
    write_csv('shift_revenue_scenarios.csv',revenue)
    write_csv('shift_choice_workload.csv',time)
    write_csv('time_sensitivity.csv',sens)
    impact_report(revenue,time,sens)


if __name__=='__main__':
    main()
