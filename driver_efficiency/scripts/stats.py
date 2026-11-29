"""Driver-clustered contrasts and paired means without third-party packages."""
from collections import defaultdict
from math import sqrt, erfc

def infer(effect,influence,n,clusters,**extra):
    se=sqrt(sum(x*x for x in influence)*clusters/max(1,clusters-1))
    return dict(effect=effect,low=effect-1.96*se,high=effect+1.96*se,
        p=erfc(abs(effect)/(sqrt(2)*se)) if se else None,n=n,drivers=clusters,**extra)

def paired(rows):
    by=defaultdict(lambda:[0.,0])
    for driver,difference in rows:
        group=by[driver]
        group[0]+=difference
        group[1]+=1
    n=sum(x[1] for x in by.values())
    if not n: return None
    mean=sum(x[0] for x in by.values())/n
    return infer(mean,[(total-count*mean)/n for total,count in by.values()],n,len(by))

class Contrast:
    """Common support weighted by min(n0,n1); fixed observed stratum weights."""
    def __init__(self):
        self.strata=defaultdict(lambda: [defaultdict(lambda:[0.,0]),defaultdict(lambda:[0.,0])])
    def add(self,driver,stratum,treated,outcome):
        g=self.strata[stratum][int(treated)][driver]
        g[0]+=outcome
        g[1]+=1
    def estimate(self,min_per_arm=5,sign=1):
        cells=[]
        for a,b in self.strata.values():
            n0,n1=(sum(v[1] for v in g.values()) for g in (a,b))
            if min(n0,n1)<min_per_arm: continue
            m0,m1=(sum(v[0] for v in g.values())/n for g,n in ((a,n0),(b,n1)))
            cells.append((a,b,n0,n1,m0,m1,min(n0,n1)))
        total=sum(x[-1] for x in cells)
        if not total: return None,{}
        effect=m0bar=m1bar=0.
        influence=defaultdict(float)
        for a,b,n0,n1,m0,m1,w in cells:
            w/=total
            effect+=w*(m1-m0);m0bar+=w*m0;m1bar+=w*m1
            for g,n,m,side in ((a,n0,m0,-1),(b,n1,m1,1)):
                for driver,(s,k) in g.items():
                    influence[driver]+=sign*side*w*(s-k*m)/n

        # Include stratum-composition uncertainty. In strata nested within a
        # driver, within-arm residuals cancel; the driver-level heterogeneity
        # in the standardized contrast is then the source of uncertainty.
        for a,b,n0,n1,m0,m1,w in cells:
            for driver in a.keys()|b.keys():
                share=(a.get(driver,(0,0))[1]+b.get(driver,(0,0))[1])/(n0+n1)
                influence[driver]+=sign*(w/total)*share*((m1-m0)-effect)
        return infer(sign*effect,influence.values(),sum(x[2]+x[3] for x in cells),len(influence),
            cells=len(cells),arm0=m0bar,arm1=m1bar),influence

def interaction(low,high):
    a,ai=low.estimate()
    b,bi=high.estimate()
    if a is None or b is None: return None
    ids=ai.keys()|bi.keys()
    return infer(b['effect']-a['effect'],[bi.get(k,0)-ai.get(k,0) for k in ids],
        a['n']+b['n'],len(ids),low_effect=a['effect'],high_effect=b['effect'])

def quant(values, quantiles=(.1,.25,.5,.75,.9,.95,.99)):
    v=sorted(x for x in values if x is not None)
    if not v: return {'n':0}
    def at(p):
        k=(len(v)-1)*p
        j=int(k); f=k-j
        return v[j]*(1-f)+v[min(j+1,len(v)-1)]*f
    return {'n':len(v),'min':v[0],**{f'p{int(p*100):02d}':at(p) for p in quantiles},'max':v[-1],'mean':sum(v)/len(v)}
