"""Generate standalone SVG figures from computed outcome tables."""
import csv
import json
import math
from collections import defaultdict
from html import escape
from statistics import mean
from common import OUT,WORK
from stats import quant

COLORS=['#168078','#8c56ae','#ca6b3c','#3176b0','#677d3d','#a45163']
def rows(name,folder=WORK):
    with (folder/(name+'.csv')).open(newline='') as f:
        return list(csv.DictReader(f))
def label(value): return escape(str(value))
def tick(x):
    if abs(x)>=1000: return f'{x:,.0f}'.replace(',',' ')
    if x==int(x): return str(int(x))
    return f'{x:.2f}'.rstrip('0').rstrip('.')
def begin(title,sub,w=880,h=505):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">',
            f'<title>{label(title)}</title><desc>{label(sub)}</desc><rect width="100%" height="100%" fill="#fff"/>',
            '<g font-family="system-ui, sans-serif" fill="#163544">',
            f'<text x="32" y="34" font-size="23" font-weight="650">{label(title)}</text>',
            f'<text x="32" y="60" font-size="13" fill="#4d6876">{label(sub)}</text>']
def save(name,body):
    (OUT/'figures'/f'{name}.svg').write_text('\n'.join(body+['</g>','</svg>'])+'\n')
def line(name,title,sub,series,xlabel,ylabel, bars=False, xlabelmap=None, scale_zero=True):
    w=880; h=505; l=88; r=830; top=95; bot=395
    body=begin(title,sub,w,h)
    pts=[(x,y) for _,seq in series for x,y in seq if y is not None]
    xmin,xmax=min(x for x,y in pts),max(x for x,y in pts)
    ymin=min(0,min(y for x,y in pts)) if scale_zero else min(y for x,y in pts)*.95
    ymax=max(y for x,y in pts)*1.1 or 1
    if xmin==xmax: xmax+=1
    if bars: xmin-=.6;xmax+=.6
    def px(x): return l+(r-l)*(x-xmin)/(xmax-xmin)
    def py(y): return bot-(bot-top)*(y-ymin)/(ymax-ymin)
    for i in range(6):
        y=ymin+(ymax-ymin)*i/5
        ypos=py(y)
        body.append(f'<path d="M{l} {ypos:.2f} H{r}" stroke="#e4eae9"/><text x="{l-9}" y="{ypos+4:.2f}" font-size="11" text-anchor="end">{label(tick(y))}</text>')
    for x,v in (xlabelmap.items() if xlabelmap is not None else [(xmin+(xmax-xmin)*i/7,tick(xmin+(xmax-xmin)*i/7)) for i in range(8)]):
        body.append(f'<text x="{px(x):.2f}" y="{bot+22}" font-size="11" text-anchor="middle">{label(v)}</text>')
    body+= [f'<text x="{(l+r)/2}" y="{bot+46}" font-size="13" text-anchor="middle">{label(xlabel)}</text>',
            f'<text x="24" y="{(top+bot)/2}" transform="rotate(-90 24 {(top+bot)/2})" font-size="13" text-anchor="middle">{label(ylabel)}</text>']
    legend_x=88
    for i,(tag,seq) in enumerate(series):
        color=COLORS[i%len(COLORS)]
        seq=[(x,y) for x,y in seq if y is not None]
        if bars:
            width=min(35,(r-l)/max(1,len(seq))*0.72)
            for x,y in seq:
                body.append(f'<rect x="{px(x)-width/2:.2f}" y="{min(py(y),py(0)):.2f}" width="{width:.2f}" height="{abs(py(y)-py(0)):.2f}" fill="{color}"><title>{label(tick(x)+": "+tick(y))}</title></rect>')
        else:
            poly=' '.join(f'{px(x):.2f},{py(y):.2f}' for x,y in seq)
            body.append(f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.5"/>')
            for x,y in seq:
                body.append(f'<circle cx="{px(x):.2f}" cy="{py(y):.2f}" r="3" fill="{color}"><title>{label(tick(x)+": "+tick(y))}</title></circle>')
        if tag:
            body.append(f'<circle cx="{legend_x}" cy="474" r="4" fill="{color}"/><text x="{legend_x+9}" y="478" font-size="12">{label(tag)}</text>')
            legend_x+=min(190,24+8*len(tag))
    save(name,body)
def heat(name,title,sub,xs,ys,values,xlabel,ylabel):
    w=880; h=620; l=95;r=820;top=91;bot=545
    body=begin(title,sub,w,h)
    dx=(r-l)/len(xs);dy=(bot-top)/len(ys)
    positive=[v for v in values.values() if v>=0]
    vmax=sorted(positive)[min(len(positive)-1,int(len(positive)*.97))] if positive else 1
    vmax=max(1e-9,vmax)
    for i,y in enumerate(ys):
        for j,x in enumerate(xs):
            raw=values.get((x,y))
            frac=math.sqrt(min(1,raw/vmax)) if raw is not None else 0
            paint=f'rgb({245-int(220*frac)},{249-int(126*frac)},{244-int(115*frac)})' if raw is not None else '#e7e8e9'
            body += [f'<rect x="{l+j*dx:.2f}" y="{top+i*dy:.2f}" width="{dx+.08:.2f}" height="{dy+.08:.2f}" fill="{paint}"><title>{label(f"{y} → {x}: {tick(raw)}" if raw is not None else "нет данных")}</title></rect>']
        if i%5==0 or i==len(ys)-1:
            body.append(f'<text x="{l-8}" y="{top+(i+.9)*dy:.2f}" fill="#466471" font-size="9" text-anchor="end">{label(y)}</text>')
    for j,x in enumerate(xs):
        if j%max(1,len(xs)//12)==0:
            body.append(f'<text x="{l+(j+.5)*dx:.2f}" y="{bot+17}" fill="#466471" font-size="10" text-anchor="middle">{label(x)}</text>')
    body+= [f'<text x="{(l+r)/2}" y="{bot+40}" font-size="13" text-anchor="middle">{label(xlabel)}</text>',
            f'<text x="25" y="{(top+bot)/2}" transform="rotate(-90 25 {(top+bot)/2})" font-size="13" text-anchor="middle">{label(ylabel)}</text>',
            f'<text x="{r}" y="{bot+60}" text-anchor="end" font-size="11" fill="#4d6876">Шкала: 0 → {label(tick(vmax))} и выше · серый: нет записи</text>']
    save(name,body)
def series(table,x,y,tag='',mult=1,xmult=1):
    return (tag,[(float(a[x])*xmult,float(a[y])*mult) for a in table if a[y]!=''])

line('01_hourly_revenue','Выручка за час смены','35 705 смен · выручка по завершениям внутри смены · правая группа ≥ 2 000 ₽/ч',
     [series(rows('hour_hist'),'bin','n',xmult=50)],'₽/ч','смен',bars=True)
line('02_shift_duration','Продолжительность смен','35 705 смен · шаг 30 минут · последняя группа 8+ часов',
     [series(rows('shift_duration'),'duration_bin','n',xmult=.5)],'часов между началом и концом','смен',bars=True)
for name,title,num,xname in [('bids','Выручка и количество ставок','03','в среднем ставок'),
                           ('notifications','Выручка и число уведомлений','04','в среднем уведомлений'),
                           ('pickup','Выручка и пробег на подачу','05','в среднем км подачи')]:
    line(num+'_'+name+'_gross',title,'Средняя выручка в группе смен · все даты · описательная связь',
         [series(rows(name+'_gross'),'value','gross')],xname,'₽ за смену')
t=rows('price_cycle')
line('06_price_cycle','Цена заказа и реализованная доходность','Тест 18–21 декабря · завершённые поездки · последняя группа 1 200+ ₽',
     [series(t,'bin','gross_hour','Подача и поездка',xmult=100),series(t,'bin','with_wait','С наблюдаемым ожиданием',xmult=100)],
     'нижняя граница цены пассажира, ₽','выручка, ₽/ч')
p=rows('bid_premium')
line('07_win_premium','Размер ставки и вероятность выигрыша','Тест 18–21 декабря · надбавка к цене пассажира · наблюдаемая связь',
     [('',[(i,100*float(x['win'])) for i,x in enumerate(p)])],'надбавка','выигрыш, %',xlabelmap={i:z['band'].split(': ')[1] for i,z in enumerate(p)})
line('08_win_pickup','Вероятность выигрыша и подача','Тест 18–21 декабря · последний интервал 5+ км',
     [series(rows('bid_pickup'),'bin','win',mult=100,xmult=.5)],'нижняя граница подачи, км','выигрыш, %')
t=rows('notice_wave')
line('09_notification_waves','Исходы по волнам смарт-уведомлений','Все даты · поздние волны встречаются реже · без причинной интерпретации',
     [series(t,'wave','accepted','accept',mult=100),series(t,'wave','failed','acceptFailed',mult=100),
     series(t,'wave','completion','Связанное завершение',mult=100)],'волна','доля уведомлений, %')
t=rows('notice_fatigue')
line('10_fatigue','Недавние уведомления и реакция','Тест 18–21 декабря · число уведомлений за предшествующие 5 минут · крайняя группа 8+',
     [series(t,'recent','reaction','Явная реакция',mult=100),series(t,'recent','accept','accept',mult=100),
      series(t,'recent','completion','Связанное завершение',mult=100)],'уведомлений ранее','доля, %',xlabelmap={i:(str(i) if i<8 else '8+') for i in range(9)})
t=[x for x in rows('feed_capacity') if int(x['n'])>0]
line('11_choice_overload','Размер ленты и последующая ставка','Тест 18–21 декабря · первый снимок фиксированного 30-секундного окна',
     [('',[(i,100*float(x['rate'])) for i,x in enumerate(t)])],'заказов в снимке','ставка до конца окна, %',
     xlabelmap={i:z['size'] for i,z in enumerate(t)})
t=rows('choice_rank_hist')
line('12_chosen_order_rank','Ранг выбранного заказа','Тест · 51 тыс. связанных ставок из ленты с ≥2 альтернативами включая выбранную · ранг 16 означает 16+',
     [(p,[(int(x['rank']),int(x['n'])) for x in t if x['policy']==p]) for p in ('M1','M2','M3','M4','M5')],
     'ранг выбора в историческом снимке','ставок',xlabelmap={i:str(i) if i<16 else '16+' for i in range(1,17)})
zsort=lambda z:(int(z) if z.isdigit() else 999,z)
tr=rows('transitions')
zs=sorted({x['from_zone'] for x in tr}|{x['to_zone'] for x in tr},key=zsort)
heat('13_zone_transitions','Матрица зон завершённых поездок','Число поездок внутри смены · происхождение → назначение',
     zs,zs,{(x['to_zone'],x['from_zone']):float(x['rides']) for x in tr},'зона назначения','зона подачи')
tr=rows('zone_demand_map')
zs=sorted({x['zone'] for x in tr},key=zsort)
heat('14_zone_demand','Спрос по зонам и часам','Среднее число заказов на наблюдаемый 15-минутный интервал · все даты',
     list(range(24)),zs,{(int(x['hour']),x['zone']):float(x['avg_orders']) for x in tr},'час суток','зона')
tr=rows('zone_return_map')
zs=sorted({x['to_zone'] for x in tr},key=zsort)
heat('15_zone_potential','Выручка в следующие 30 минут','Тест · завершения с полным окном до конца смены · ячейка показана при n ≥ 10',
     list(range(24)),zs,{(int(x['hour']),x['to_zone']):float(x['gross']) for x in tr if int(x['n'])>=10},'час завершения','зона назначения')
tr=[x for x in rows('zone_value_observed') if int(x['n'])>=50]
selected=tr[:6]+tr[-6:]
line('16_terminal_value','Зоны с высокой и низкой следующей выручкой','Наблюдаемая выручка в следующие 30 минут · тест · зоны с ≥ 50 завершениями',
     [('',[(i,float(x['gross'])) for i,x in enumerate(selected)])],'зона назначения','₽ за следующие 30 минут',
     bars=True,xlabelmap={i:x['to_zone'] for i,x in enumerate(selected)})
t=rows('driver_segments',OUT)
line('17_driver_segments','Наблюдаемые сегменты водителей','Четыре кластера по поведению в обучении · координаты отражают доли наблюдаемых ставок',
     [series(t,'segment','feed','Ставки из ленты',mult=100),series(t,'segment','premium','Выше цены пассажира',mult=100),
      series(t,'segment','win','Выигрыш',mult=100)],'номер кластера','доля ставок, %',xlabelmap={i:str(i) for i in range(1,5)})
line('18_revenue_trajectory','Накопленная выручка смены','В каждой точке только смены, продолжавшиеся как минимум до этого времени · состав группы меняется',
     [series(rows('gross_trajectory'),'m','gross')],'минут от старта','средняя выручка, ₽')
t=[x for x in rows('model_comparison',OUT) if x['split']=='test' and x['regime']=='conditional' and x['policy'] in ('M0','M1','M2','M3','M4','M5','M6','M7_60','M7_120','M7_240','Lab')]
t.sort(key=lambda x:(x['policy']=='Lab',x['policy']))
line('19_policy_revenue','Модельная выручка по стратегиям','Drivee Lab · условная вероятность успеха · отложенные смены · одинаковые seed внутри смены',
     [('',[(i,float(x['gross'])) for i,x in enumerate(t)])],'политика','средняя выручка, ₽',
     bars=True,xlabelmap={i:x['policy'] for i,x in enumerate(t)})
fr=[x for x in rows('pareto_frontier',OUT) if x['split']=='test' and x['regime']=='conditional' and x['proxy']=='offers']
allx=[x for x in rows('model_comparison',OUT) if x['split']=='test' and x['regime']=='conditional']
line('20_pareto','Граница выручки и числа предложений','Drivee Lab · тест · точки с ранней остановкой включены · порог по средней выручке M2',
     [('Парето',sorted((float(x['workload']),float(x['gross'])) for x in fr)),
      ('M2',[(float(x['offers']),float(x['gross'])) for x in allx if x['policy']=='M2'])],
     'среднее число предложений','средняя выручка, ₽')
t=rows('notice_retention',OUT)
line('21_notification_retention','Сохранение успешных уведомлений','Отложенный период · ранжирование по вероятности связанного завершения',
     [series(t,'keep_share','gross_share','Историческая выручка',mult=100,xmult=100),
      series(t,'keep_share','completion_share','Связанные завершения',mult=100,xmult=100)],
     'сохранено уведомлений, %','сохранено исторических исходов, %')
print('Saved',len(list((OUT/'figures').glob('*.svg'))),'SVG figures')
