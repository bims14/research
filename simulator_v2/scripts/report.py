"""Acceptance gate and paired validation statistics."""
import csv,gzip,hashlib,json,math
from collections import defaultdict,Counter
from statistics import mean
from html import escape
from common import *

data=list(rows(OUT/'paired_replay.csv'))
fit=json.loads((WORK/'calibrated.json').read_text())
lifecycle=json.loads((OUT/'lifecycle.json').read_text())
metrics=('gross','gross_hour','rides','bids','pickup','drive','gap','price','zero','feed_size','notices','notice_reactions','feed_bids','notice_bids')
must=set(metrics[:11])
ints={'rides','bids','notices','notice_reactions','feed_bids','notice_bids'}
for r in data:
    for k in metrics:
        if k in ('gross_hour','price','zero'):continue
        r[k]=float(r[k]) if r[k]!='' else None
    r['hours']=float(r['hours'])
    r['gross_hour']=r['gross']/r['hours']
    r['price']=r['gross']/r['rides'] if r['rides'] else None
    r['zero']=int(r['gross']==0)
    r['gap_n']=int(r['gap_n'])
group=defaultdict(list)
for r in data:
    for col in ('all',f"band:{r['band']}",f"zone:{r['zone']}", f"day:{r['day']}"):
        group[r['split'],col].append(r)
def q(v,x):
    v=sorted(n for n in v if n is not None)
    if not v:return None
    y=(len(v)-1)*x;i=int(y)
    return v[i]+(v[min(len(v)-1,i+1)]-v[i])*(y-i)
def weighted(rs,k):
    if k=='price':return sum(r['gross'] for r in rs),sum(r['rides'] for r in rs)
    if k=='gap':return sum((r[k] or 0)*r['gap_n'] for r in rs),sum(r['gap_n'] for r in rs)
    x=[r[k] for r in rs if r[k] is not None]
    return sum(x),len(x)
def compare(seq,k):
    h=[r for r in seq if r['side']=='historical'];s=[r for r in seq if r['side']=='simulated']
    a,b=weighted(h,k);x,y=weighted(s,k)
    if not b or not y:return None
    hv,sv=a/b,x/y
    cl=defaultdict(lambda:[[],[]])
    for r in h:cl[r['driver']][0].append(r)
    for r in s:cl[r['driver']][1].append(r)
    influence=[]
    for rh,rs in cl.values():
        g,n=weighted(rh,k);j,m=weighted(rs,k)
        influence.append((j-sv*m)/y-(g-hv*n)/b)
    g=len(influence)
    se=math.sqrt(g/max(1,g-1)*sum(t*t for t in influence))
    eps=sv-hv;rel=eps/hv if hv else None
    gate=(abs(eps)<=.02 if k=='zero' else rel is not None and abs(rel)<=.1)
    return dict(historical=hv,simulated=sv,difference=eps,relative=rel,low95=eps-1.96*se,high95=eps+1.96*se,
        shifts=len({r['shift'] for r in h}),drivers=g,gate_metric=k in must,point_target=gate,
        historical_q10=q((r[k] for r in h),.1),historical_median=q((r[k] for r in h),.5),historical_q90=q((r[k] for r in h),.9),
        simulated_q10=q((r[k] for r in s),.1),simulated_median=q((r[k] for r in s),.5),simulated_q90=q((r[k] for r in s),.9))
flat=[]
for (part,col),rs in sorted(group.items()):
    if col!='all' and len({r['shift'] for r in rs})<20:continue
    for k in metrics:
        x=compare(rs,k)
        if x:flat.append(dict(split=part,segment=col,metric=k,**x))
write(OUT/'validation_metrics.csv',flat)
summary={p:{r['metric']:r for r in flat if r['split']==p and r['segment']=='all'} for p in ('validation','test')}
fail={p:[k for k in sorted(must) if k not in a or not a[k]['point_target']] for p,a in summary.items()}
passed=not any(fail.values())
status='validated' if passed else 'failed'
dump(OUT/'validation_gate.json',dict(status=status,criteria='<=10% per main metric; <=2pp zero-shift share in validation and test',missed=fail))
reason='Заблокировано: среда не прошла критерии валидности' if not passed else 'Требуется сопоставимый порт существующей SMDP; не выполнено'
write(OUT/'strategy_comparison.csv',[dict(policy='historical_behavior',status='evaluated',n_shifts=summary['test']['gross']['shifts'],
        sim_gross=summary['test']['gross']['simulated'],reason='Единственный базис калибровки и проверки')]+[
      dict(policy=k,status='not_run',n_shifts=0,sim_gross='',reason=reason)
      for k in ('nearest','revenue_per_hour','static_threshold','probability_score','pickup_limit','smdp')])
def fmt(x,d=1):return f'{x:,.{d}f}'.replace(',',' ').replace('.',',')
def svg(series,key_,title,upper=1.):
    h=[x[key_] for x in series if x['side']=='historical' and x[key_] is not None]
    s=[x[key_] for x in series if x['side']=='simulated' and x[key_] is not None]
    mx=max(.001,q(h,upper),q(s,upper))
    body=['<svg xmlns="http://www.w3.org/2000/svg" width="860" height="460" viewBox="0 0 860 460">',
        f'<title>{escape(title)}</title><rect width="100%" height="100%" fill="#fff"/>',
        '<g font-family="system-ui,sans-serif" fill="#193643">',
        f'<text x="44" y="39" font-size="23">{escape(title)}</text>',
        '<text x="44" y="63" font-size="13">Тест 18–21 декабря · эмпирическая функция распределения</text>']
    for i in range(6):
        y=370-52*i
        body+=[f'<path d="M82 {y}H810" stroke="#dce7e9"/>',f'<text x="38" y="{y+4}" font-size="12">{i/5:.1f}</text>',
               f'<text x="{82+728*i/5}" y="393" font-size="12" text-anchor="middle">{fmt(mx*i/5,1)}</text>']
    ks=0;hh=sorted(h);ss=sorted(s)
    from bisect import bisect_right
    for i,(r,col,label) in enumerate(((hh,'#1b7f73','История'),(ss,'#9960a8','Симуляция'))):
        data_=[(0,bisect_right(r,0)/len(r))]
        for e in sorted(set(r)):
            if 0<e<=mx:
                data_.append((e,bisect_left(r,e)/len(r)))
                data_.append((e,bisect_right(r,e)/len(r)))
        data_.append((mx,bisect_right(r,mx)/len(r)))
        pts=' '.join(f'{82+728*x/mx:.2f},{370-260*y:.2f}' for x,y in data_)
        body.append(f'<polyline fill="none" stroke="{col}" stroke-width="2.2" points="{pts}"/>')
        body.append(f'<text x="{300+i*168}" y="432" fill="{col}">{label}</text>')
    for e in set(hh+ss):ks=max(ks,abs(bisect_right(hh,e)/len(hh)-bisect_right(ss,e)/len(ss)))
    (OUT/'figures'/f'{key_}.svg').write_text('\n'.join(body+['</g></svg>']))
    return ks
from bisect import bisect_left
test=group['test','all']
dist={}
names={'gross':'Выручка за смену, ₽','gross_hour':'Выручка за час, ₽/ч','rides':'Завершённые поездки','bids':'Отправленные ставки',
       'pickup':'Подача, км','drive':'Время за рулём, с','gap':'Интервал до следующего выигрыша, с','price':'Средний чек смены, ₽',
       'zero':'Нулевая выручка','feed_size':'Средний размер ленты','notices':'Полученные уведомления'}
for k,title in names.items():
    if k!='zero':dist[k]=svg(test,k,title,.99)
dump(OUT/'distribution_distances.json',dist)
param=[]
def parameter(group,key,value,n,rule):
    param.append(dict(component=group,parameter=key,estimate=value,n=n,source=rule))
parameter('market','exposure_age_support_s',lifecycle['exposure_support_s'],'', 'p99.5 возраста последнего обучающего снимка; не закрытие заказа')
parameter('feed_reach','observed_directional_pairs',len(fit['feed_reach']['pairs']),'',
          'снимки 1–14 декабря с наблюдаемой подачей в радиусе')
parameter('feed_size','training_snapshots',fit['counts']['feed_size_train_panels'],
          fit['counts']['feed_size_train_panels'],'гистограммы числа показанных заказов, 1–14 декабря')
parameter('feed_size','trained_contexts',len(fit['feed_size']),'','иерархия зоны, часа, рынка и радиуса')
for k,c in fit['feed_refresh_counts'].items():
    parameter('feed_refresh',k,c['events'],c['events']+c['censored'],
              'число наблюдаемых обновлений; интервалы цензурированы при смене состояния')
for k,v in lifecycle['training_counts'].items():parameter('market','outcomes_'+k,v,v,'срез до 15 декабря')
for group,vs in fit['samples'].items():
    for key,a in sorted(vs.items()):
        if not a:continue
        parameter(group,key,f'{q(a,.1):.4g}|{q(a,.5):.4g}|{q(a,.9):.4g}',fit['n_samples'][group][key],'p10|p50|p90, обучающий резервуар')
for group,val in fit['stats'].items():
    if val.get('*'):
        n,y=val['*']
        parameter(group,'global_parent',y/n,n,'отношение к взвешенному риску, для интенсивности на секунду')
for k,v in zip(('pickup_km','log_ask','log_duration','log_age'),fit['beta']):
    parameter('choice_logit',k,v,fit['counts']['choice_sets'],'условный логит по множеству выбора')
for k,v in fit['smoothing'].items():parameter('auction',k+'_k',v,'','log loss на валидации')
write(OUT/'parameter_estimates.csv',param)
with (OUT/'fitted_model.json.gz').open('wb') as f:
    f.write(gzip.compress(json.dumps(fit,separators=(',',':')).encode(),mtime=0))
co=json.loads((OUT/'cohort_summary.json').read_text())
md=f"""# Валидация событийного симулятора

Среда **{'прошла' if passed else 'не прошла'}** заранее заданный допуск. Проверялась только историческая поведенческая политика. В валидации {co['selected_shifts']['validation']} смен, на тесте {co['selected_shifts']['test']} смен и {co['drivers']['test']} водителей с {len(co['seeds'])} прогонами. Отбор стратифицирован по дате и четырёхчасовой полосе, длительность 15 минут – 4 часа. Для {co['initial_excluded']} отобранных смен не было раннего наблюдаемого состояния с известной зоной и радиусом. Численные параметры фильтра оценены на обучающем периоде. Ошибка прежнего фильтра выявлена на этих тестовых сменах, поэтому этот прогон сравним с прежним, а для независимой проверки исправления нужен новый период.

Обучение 1–14 декабря, калибровочные проверки 15–17, тест 18–21 декабря. Интервалы для разницы построены по водителям; повторные прогоны внутри водителя не являются независимыми. Порог — не более 10% среднего отклонения, для нулевой выручки 2 п. п., на обоих отложенных периодах. Дистанция распределений дана отдельно, это максимальный вертикальный разрыв эмпирических функций, без p-value.

| Метрика | История | Симуляция | Изменение | 95% ДИ разницы | Порог |
|---|---:|---:|---:|---:|---|
"""
for k,r in summary['test'].items():
    if k not in names:continue
    scale=100 if k=='zero' else 1
    delta=fmt(r['difference']*100)+' п. п.' if k=='zero' else fmt((r['relative'] or 0)*100)+'%'
    md+=f"| {names[k]} | {fmt(r['historical']*scale,2)} | {fmt(r['simulated']*scale,2)} | {delta} | [{fmt(r['low95']*scale,2)}; {fmt(r['high95']*scale,2)}] | {'да' if r['point_target'] else 'нет'} |\n"
md+=f"""
Сегменты по часу старта, дню и стартовой зоне с ≥20 сменами опубликованы в [validation_metrics.csv](validation_metrics.csv). Графики показывают одинаково взвешенные смены; медианы и хвосты даны в CSV. Цена завершённой поездки — общая выручка, делённая на число завершений. Интервалы от конца поездки до выигрыша взвешены по числу измеримых интервалов. Выручка за час использует всю номинальную длительность. Поездка после окончания не добавляет выручку; наблюдаемые секунды и километры подачи частично относятся к горизонту. В истории время за рулём приближено объединением интервалов подтверждённых завершений; фактические паузы и перемещения неизвестны.

**Решение по следующему этапу.** {'Все агрегатные допуски пройдены.' if passed else 'Сравнение альтернативных алгоритмов не запускалось. По этому replay нельзя сделать надёжный вывод о том, какая политика экономически лучше.'} [Статус по каждой стратегии](strategy_comparison.csv)

Исторические профили не используют фактически увиденные будущие снимки и победы этого водителя после начального состояния. Лента, решения, конкурирующие закрытия, ставки, срывы и поездки генерируются заново. Поэтому более хорошее соответствие одной метрике не гарантирует соответствия остальным. [Распределения](figures/) · [Порог среды](validation_gate.json)
"""
(OUT/'validation_report.md').write_text(md)
print('gate',fail)
for k,r in summary['test'].items():print(k,round(r['historical'],3),round(r['simulated'],3),r['point_target'])
