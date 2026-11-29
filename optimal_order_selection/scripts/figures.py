"""Standalone SVG graphics for the stochastic model and held-out replay."""
from collections import defaultdict
from html import escape
from pathlib import Path
import math
from common import OUT,csvrows

def rows(name):return list(csvrows(name+'.csv',OUT))
def num(x):return float(x)
P=OUT/'figures'
P.mkdir(exist_ok=True)
colors=['#08786d','#526fba','#b96437','#8d519c','#407681']
def esc(x):return escape(str(x))
def lab(x):
    if abs(x)>100: return f'{x:,.0f}'.replace(',',' ')
    return f'{x:.2f}'.rstrip('0').rstrip('.')
def hdr(title,desc,w=920,h=540):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" role="img" viewBox="0 0 {w} {h}">',
        f'<title>{esc(title)}</title><desc>{esc(desc)}</desc><rect width="100%" height="100%" fill="#fff"/>',
        f'<g font-family="system-ui,sans-serif" fill="#203645"><text x="34" y="38" font-weight="650" font-size="24">{esc(title)}</text>',
        f'<text x="34" y="65" font-size="13" fill="#536a77">{esc(desc)}</text>']
def text(x,y,t,st='start',size=12):
    return f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{st}" font-size="{size}">{esc(t)}</text>'
def save(name,body):
    (P/(name+'.svg')).write_text('\n'.join(body+['</g>','</svg>'])+'\n')
def line(name,title,desc,series,xl,yl,points=False,zero=True):
    w=920;h=540;L=109;R=876;T=100;B=412
    out=hdr(title,desc,w,h)
    pts=[(x,y) for _,ss in series for x,y in ss]
    lo,hi=min(x for x,y in pts),max(x for x,y in pts)
    mi,ma=min(y for x,y in pts),max(y for x,y in pts)
    if zero: mi=min(0,mi)
    ma+=max(1e-6,(ma-mi)*.08)
    if hi==lo:hi+=1
    def fx(x):return L+(x-lo)/(hi-lo)*(R-L)
    def fy(y):return B-(y-mi)/(ma-mi)*(B-T)
    for i in range(6):
        y=mi+(ma-mi)*i/5;u=fy(y)
        out.extend((f'<path d="M{L} {u:.2f}H{R}" stroke="#e0e8eb"/>',text(L-10,u+4,lab(y),'end',11)))
    for i in range(8):
        x=lo+(hi-lo)*i/7
        out.append(text(fx(x),B+25,lab(x),'middle',11))
    out.append(text((L+R)/2,B+53,xl,'middle',13))
    out.append(f'<text x="22" y="{(T+B)/2}" text-anchor="middle" transform="rotate(-90 22 {(T+B)/2})">{esc(yl)}</text>')
    xleg=L
    for i,(name0,ss) in enumerate(series):
        col=colors[i%len(colors)]
        if not points:
            out.append('<polyline stroke="'+col+'" stroke-width="2.4" fill="none" points="'+
                ' '.join(f'{fx(x):.2f},{fy(y):.2f}' for x,y in ss)+'"/>')
        for x,y in ss:
            out.append(f'<circle cx="{fx(x):.2f}" cy="{fy(y):.2f}" r="3" fill="{col}"><title>{esc(lab(x)+", "+lab(y))}</title></circle>')
        if name0:
            out.extend((f'<circle cx="{xleg}" cy="503" r="4" fill="{col}"/>',text(xleg+9,507,name0)))
            xleg+=min(220,max(95,8*len(name0)+24))
    save(name,out)
def interval(name,title,desc,series,xl):
    w=920;h=max(430,153+30*len(series));L=245;R=875;T=112;B=h-68
    out=hdr(title,desc,w,h)
    lo=min(0,min(r[2] for r in series));hi=max(0,max(r[3] for r in series))
    span=max(1e-7,hi-lo);lo-=.04*span;hi+=.04*span
    def fx(x):return L+(x-lo)/(hi-lo)*(R-L)
    out.append(f'<path d="M{fx(0):.2f} {T-14}V{B+9}" stroke="#66818c" stroke-dasharray="4 4"/>')
    for i,(tag,x,a,b) in enumerate(series):
        y=T+(B-T)*(i+.5)/len(series);col=colors[0] if x>=0 else colors[2]
        out+= [text(L-13,y+4,tag,'end'),f'<path d="M{fx(a):.2f} {y:.2f}H{fx(b):.2f}" stroke="{col}" stroke-width="3"/>',
               f'<circle cx="{fx(x):.2f}" cy="{y:.2f}" r="4.5" fill="{col}"><title>{esc(lab(x))}</title></circle>']
    for j in range(7):
        x=lo+(hi-lo)*j/6;out.append(text(fx(x),B+27,lab(x),'middle',11))
    out.append(text((L+R)/2,B+51,xl,'middle',13))
    save(name,out)

def all_figures():
    wait=rows('wait_survival')
    s=[(k,[(num(r['seconds']),num(r[field])) for r in wait]) for k,field in
       [('Тест: конец окна','test_upper_wait_survival'),('Тест: начало окна','test_lower_wait_survival'),
        ('Обучение: общая экспонента','train_homogeneous')]]
    line('01_waiting_survival','Время до следующего нового подходящего предложения',
         'Остаётся в наблюдаемом сегменте; уход из него цензурирует ожидание',s,'секунды','P(T > t)')
    gap=[r for r in rows('interarrival_empirical') if num(r['seconds'])<=60]
    line('02_interarrival','Интервал между наблюдаемыми пачками',
         'Тест · только непрерывные сегменты · хвост выше 60 с не показан',
         [('',[(num(r['seconds']),num(r['n'])) for r in gap])],'секунды','число интервалов')
    pit=rows('count_pit')
    line('03_poisson_pit','Диагностика неоднородной модели счёта',
         'Случайный PIT по целочисленным счетам; плоская линия соответствует равномерной калибровке',
         [('Наблюдение',[(num(r['low'])+.025,num(r['observed'])) for r in pit]),
          ('Равномерное',[(0,num(pit[0]['expected'])),(1,num(pit[0]['expected']))])],'квантиль PIT','число интервалов')
    cal=rows('bid_calibration')
    line('04_calibration','Калибровка двух стадий ставки','Тест · только наблюдавшиеся ставки, завершение условно на выигрыше',
         [('Идеальная калибровка',[(0,0),(1,1)])]+[(p,[(num(r['prediction']),num(r['rate'])) for r in cal if r['task']==p]) for p in ('win','complete')],
         'предсказанная вероятность','наблюдаемая доля')
    dc=rows('shapley_decomposition')
    interval('05_replay_decomposition','Что меняет прогноз выручки replay','Разложение Шепли, все 32 комбинации; интервалы кластеризованы по водителю',
             [(r['factor'],num(r['effect']),num(r['low95']),num(r['high95'])) for r in dc if r['outcome']=='gross'],'изменение выручки, ₽ на смену')
    ts=rows('strategy_test')
    normal=[r for r in ts if r['regime']=='normal']
    interval('06_strategy_revenue','Стратегии и разница в выручке','Тест · 120 смен × 6 seed · эффект к ближайшему; одна смена на водителя',
             [(r['policy'],num(r['gross_effect']),num(r['gross_low95']),num(r['gross_high95'])) for r in normal],
             'разница, ₽ за смену')
    pareto=rows('pareto')
    for ax,tag in [('drive','Время за рулём, с'),('pickup','Подача, км'),('bids','Ставки'),('line','Время работы, с')]:
        pp=[r for r in pareto if r['split']=='test' and r['workload']==ax]
        line('07_pareto_'+ax,'Граница Парето · '+tag,'Тестовый фронт иллюстративен; выбранные варианты фиксируются на валидации',
             [('Все политики',[(num(r['amount']),num(r['gross'])) for r in pp]),
              ('Фронт',[(num(r['amount']),num(r['gross'])) for r in pp if r['pareto']=='True']),
              ('Ближайший',[(num(r['amount']),num(r['gross'])) for r in pp if r['policy']=='nearest'])],tag,'выручка, ₽',
             points=True,zero=False)
    t=[r for r in ts if r['policy']=='smdp']
    interval('08_sensitivity','Чувствительность SMDP к условиям','Возмущения относительно калиброванной среды · изменение к ближайшему в каждом режиме',
             [(r['regime'],num(r['gross_effect']),num(r['gross_low95']),num(r['gross_high95'])) for r in t],'разница выручки, ₽')
    t=rows('revenue_constraints')
    ni=[r for r in rows('noninferiority') if r['revenue_floor']=='1.0' and r['comparator']=='nearest']
    interval('09_noninferiority','Строгая граница сохранения выручки','Нижняя односторонняя 95% граница и оценка разницы по валовой выручке. Решение после Холма в CSV.',
             [(r['policy'],num(r['effect']),num(r['lower_one_sided95']),num(r['effect'])) for r in ni],'R политики − R ближайшего, ₽')
