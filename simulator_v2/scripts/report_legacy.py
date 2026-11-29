"""Publish paired accuracy against one history, with driver-clustered intervals."""
from collections import defaultdict
from statistics import mean
import random

from common import OUT, rows, write

MODELS=('legacy_baseline','legacy_smart','v2')
METRICS={
    'gross':'Выручка за смену, ₽',
    'gross_hour':'Выручка за час, ₽',
    'rides':'Завершённые поездки за смену',
    'bids':'Ставки за смену',
    'pickup':'Пробег подачи за смену, км',
    'drive':'Подача и поездки за смену, мин',
    'zero':'Смены без поездок, %',
}

def extract(r):
    data={k:float(r[k]) for k in ('gross','rides','bids','pickup','drive')}
    data['gross_hour']=data['gross']/float(r['hours'])
    data['drive']/=60
    data['zero']=100*(data['rides']==0)
    return data

historical={}
outcomes=defaultdict(list)
for row in rows(OUT/'paired_replay.csv'):
    sid=row['shift']
    if row['side']=='historical':
        historical[sid]=(row['split'],row['driver'],extract(row))
    else:
        outcomes[sid,'v2'].append(extract(row))
for row in rows(OUT/'legacy_replay.csv'):
    outcomes[row['shift'],row['system']].append(extract(row))

def interval(groups):
    rng=random.Random(20251221)
    x=[]
    for _ in range(2000):
        chosen=rng.choices(groups,k=len(groups))
        x.append(sum(a for _,a in chosen)/sum(n for n,_ in chosen))
    x.sort()
    return x[49],x[1949]

summary={}
for split in ('validation','test'):
    cohort=[(sid,driver,data) for sid,(part,driver,data) in historical.items() if part==split]
    for metric in METRICS:
        for model in MODELS:
            h=[]
            y=[]
            by_driver=defaultdict(lambda:[0,0.])
            for sid,driver,data in cohort:
                value=data[metric]
                estimates=outcomes[sid,model]
                assert len(estimates)==3
                estimate=mean(x[metric] for x in estimates)
                h.append(value); y.append(estimate)
                by_driver[driver][0]+=1;by_driver[driver][1]+=estimate-value
            low,high=interval(list(by_driver.values())) if metric=='gross' else ('','')
            summary[split,metric,model]=dict(split=split,metric=metric,model=model,shifts=len(h),
                historical=mean(h),simulated=mean(y),bias=mean(y)-mean(h),
                mean_abs_error_by_shift=mean(abs(i-j) for i,j in zip(h,y)),low95=low,high95=high)
write(OUT/'legacy_comparison.csv',list(summary.values()))

def fmt(x):
    return format(x,',.2f').replace(',',' ').replace('.',',')

title=['# Сравнение двух движков Drivee Lab на одинаковых сменах','',
       'Сопоставлены 339 валидационных смен 15–17 декабря и 643 тестовых смены 18–21 декабря 2025 года. Для каждой смены использованы три seed (109, 577, 1091) и общий исторический ориентир из тех же CSV. Старт каждого прогона привязан к первому допустимому снимку v2 с общей зоной, радиусом и концом смены. Выручка за час делится на полную историческую длительность. Одинаковые номера seed обеспечивают повторяемость каждого движка. Случайные события двух реализаций не синхронизированы.','',
       '| Тестовая метрика | История | Старый, обычный | Старый, умный | Событийный v2 |',
       '|---|---:|---:|---:|---:|']
for metric,label in METRICS.items():
    batch=[summary['test',metric,m] for m in MODELS]
    title.append('| '+label+' | '+' | '.join(fmt(x) for x in [batch[0]['historical'],*(b['simulated'] for b in batch)])+' |')
title+=['','В старом обычном режиме движок предпочитает ближайший заказ. Старый умный режим использует свою оценку доходности и настройки интерфейса по умолчанию. V2 использует обученное историческое поведение. На результаты влияют одновременно правила рынка и выбора. Поэтому таблица измеряет соответствие каждого готового режима историческим данным. Она не оценивает чистый эффект перехода на событийный механизм и не оценивает экономическую пользу рекомендаций.',
        '', 'У старого движка используются фактические зарегистрированные отмены и конкурентные закрытия. V2 получает исходный поток заказов и моделирует закрытия. У обоих движков одно начало и один конец, а правила формирования сценария внутри разные. Ставка в старом движке соответствует сумме ответов «принята» и «проиграна». Отклонённое водителем предложение не считается ставкой. Старый счётчик предложений не сопоставляется со смарт-уведомлениями v2. Пробег подачи в истории наблюдаем только для допустимых завершённых поездок, в симуляции возможна частичная подача до конца смены.',
        '', 'Доверительные интервалы для смещения выручки рассчитаны парным бутстрепом по водителям на 2 000 перевыборках. CSV содержит оценку как средних отклонений, так и средней абсолютной ошибки по отдельным сменам после усреднения трёх seed. Среднее отклонение может скрывать ошибки, которые компенсируют друг друга.',
        '', '[Таблица по обоим периодам](legacy_comparison.csv) · [Парные прогоны старого движка](legacy_replay.csv) · [Проверка исходного TypeScript](legacy_verification.json) · [Парные прогоны v2 и истории](paired_replay.csv)']
(OUT/'legacy_comparison.md').write_text('\n'.join(title)+'\n')
for model in MODELS:
    r=summary['test','gross',model]
    print(model,{name:round(r[name],2) for name in
          ('historical','simulated','bias','mean_abs_error_by_shift','low95','high95')})
