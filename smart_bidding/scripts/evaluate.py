"""Exploratory action support, conditional price curves and economics under stated scenarios."""
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

from prepare import OUT, WORK, read

MIN_CELL = 30
MIN_EXACT = 5


def save(name, rows):
    rows = list(rows)
    with (OUT / name).open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def bucket(value):
    return sum(value > limit for limit in (-.001, .001, .075, .15, .23))


def context(row):
    return (int(row["source"]), sum(row["ask"] > x for x in (200, 400)),
            sum(row["pickup"] > x for x in (0, .5, 1.5, 3)),
            int(row["rivals"] > 0))


def bounded(value):
    return min(1-1e-8, max(1e-8, value))


def tilt(probability, premium, elasticity):
    p = bounded(probability)
    odds = p / (1-p) * math.exp(-elasticity * max(0., premium)/.1)
    return odds/(1+odds)


def value(row, price, pwin, completion, retry, win_lag, decline_lag, costs):
    commission, per_km, fixed = costs
    pickup = max(0., row["pickup"])
    pod = pwin*completion
    abort = pwin*(1-completion)
    trip_minutes = 60*row["trip"] + 3600*pickup/25
    seconds = (1-pwin)*(decline_lag+retry) + abort*(win_lag+90+retry) + pod*(win_lag+trip_minutes+retry)
    revenue = price*pod
    km = pod*(row["km"]+pickup)+abort*.33*pickup
    margin = revenue*(1-commission)-per_km*km-fixed*seconds/3600
    return dict(price=price, win=pwin, done=pod, revenue=revenue, margin=margin, seconds=seconds,
                hourly=margin*3600/max(1,seconds), abort=abort, pickup=pickup*(pod+.33*abort))


def main():
    counts, totals, exact, positives = Counter(), Counter(), Counter(), Counter()
    before = defaultdict(list)
    alternative_rates = defaultdict(lambda:[0.,0.])
    references = {}
    held = defaultdict(set)
    factual = defaultdict(lambda: [0, 0, 0, 0.])
    for r in read("bid_features.csv"):
        row = {k: float(v) for k,v in r.items()}
        key = context(row)
        a = bucket(row["markup"])
        day, bidid = int(row["day"]), int(row["bid_id"])
        if day<=14:
            counts[key,a]+=1
            positives[key,a]+=int(row["win"])
            totals[key]+=1
            exact[int(row["ask"]),int(row["bid"])]+=1
            if row["win"] and row["wait"]>=0:
                before[int(row["source"])].append(row["wait"])
            if row["done"] and row["cycle"]>0:
                z=row["origin"],int(row["hour"])//4
                alternative_rates[z][0]+=row["bid"]
                alternative_rates[z][1]+=row["cycle"]
        elif day>=18:
            cell=factual[int(row["shift"])]
            cell[0]+=1
            cell[1]+=int(row["win"])
            cell[2]+=int(row["done"])
            cell[3]+=row["bid"]*row["done"]
            if bidid%11==0:
                references[bidid]=row
                held[key].add(bidid)
    support=[]
    for key in sorted(set(totals)|set(held)):
        for a in range(6):
            n=counts[key,a]
            support.append(dict(source=key[0],ask_band=key[1],pickup_band=key[2],prior_rival=key[3],action_bin=a,
                n=n,total=totals[key],share=n/totals[key] if totals[key] else 0,observed_win=positives[key,a]/n if n else "",
                diagnostic_contexts=len(held[key]),eligible=n>=MIN_CELL))
    save("bid_support.csv",support)

    candidate = defaultdict(dict)
    for r in read("candidate_predictions.csv"):
        bidid=int(r["bid_id"])
        row=references[bidid]
        mark=float(r["requested_markup"])
        price=float(r["candidate"])
        actual=price/row["ask"]-1
        n=counts[context(row),bucket(actual)]
        candidate[bidid][mark]=dict(price=price,pwin=float(r["p_win"]),pdone=float(r["p_done"]),
            n=n,support=n>=MIN_CELL and exact[int(row["ask"]),int(price)]>=MIN_EXACT and row["pickup"]>=0)

    curves=defaultdict(list)
    for bidid, variants in candidate.items():
        row=references[bidid]
        groups=("all", "delivery:"+("near" if row["pickup"]<=1 else "far"),
            "trip:"+("short" if row["trip"]<=10 else "long"),"channel:"+("notification" if row["source"] else "feed"),
            "rival:"+("prior_seen" if row["rivals"] else "none_observed"),
            "demand:"+("unknown" if row["demand"]<0 else "high" if row["demand"]>row["supply"] else "low"),
            "ask:"+("low" if row["ask"]<=300 else "high"),f'zone:{int(row["origin"])}',f'clock:{int(row["hour"])//4}')
        for group in groups:
            for mark, entry in variants.items():
                if mark>=0:
                    curves[group,mark].append(entry)
    save("price_response_curves.csv",(dict(segment=g,markup=m,n=len(entries),
        supported_n=len(ok),p_win=mean(e["pwin"] for e in entries),p_done_conditional=mean(e["pdone"] for e in entries),
        supported_p_win=mean(e["pwin"] for e in ok) if ok else "",
        supported_p_complete=mean(e["pwin"]*e["pdone"] for e in ok) if ok else "",
        interpretation="prediction_on_logged_contexts") for (g,m),entries in sorted(curves.items())
        for ok in ([e for e in entries if e["support"]],)))

    res=[]
    costs=(.10,10,70)
    lags={s:median(v) for s,v in before.items()}
    scenario_specs = [
        ("observational",None,0,60,costs), ("flat",0.,0,60,costs),
        ("moderate",.45,0,60,costs), ("steep",1.1,0,60,costs),
        ("moderate_adoption_25",.45,.25,60,costs), ("moderate_adoption_75",.45,.75,60,costs),
        ("low_cost_fast_search",.45,0,30,(.05,6,40)), ("high_cost_slow_search",.45,0,150,(.20,18,120)),
    ]
    for name, elasticity, adoption, retry, costs_here in scenario_specs:
        perf=defaultdict(list)
        for bidid, variants in candidate.items():
            row=references[bidid]
            base=variants[0.]
            if not base["support"]:
                continue
            vals={}
            for mark, e in variants.items():
                if mark!=-1 and not e["support"]:
                    continue
                effective=e["price"]/row["ask"]-1
                pwin=e["pwin"] if elasticity is None or mark==-1 else tilt(base["pwin"],effective,elasticity+adoption*.9)
                pcomp=e["pdone"] if elasticity is None or mark==-1 else base["pdone"]
                vals[mark]=value(row,e["price"],pwin,pcomp,retry,lags[int(row["source"])],15,costs_here)
            base_value=vals[0.]
            options={mark:v for mark,v in vals.items() if mark>=0}
            wait_value = min(500., .3*max(0.,row["alternative"]))
            zone_to=alternative_rates[row["dest"],int(row["hour"])//4]
            zone_from=alternative_rates[row["origin"],int(row["hour"])//4]
            # Short-horizon, shrunk observational earning-rate proxy (not causal value).
            zone_value=180*(zone_to[0]/(max(1,zone_to[1])+36000)-zone_from[0]/(max(1,zone_from[1])+36000))
            def dynamic(v):
                return v["margin"]-wait_value*v["seconds"]/3600+v["done"]*zone_value
            robust=[(mark,v) for mark,v in options.items() if mark>0 and
                    value(row,v["price"],tilt(base["pwin"],v["price"]/row["ask"]-1,1.1+adoption*.9),base["pdone"],
                          retry,lags[int(row["source"])],15,costs_here)["hourly"] >
                    value(row,row["ask"],base["pwin"],base["pdone"],retry,lags[int(row["source"])],15,costs_here)["hourly"]+10]
            actions={
                "B0":(-1,vals[-1]),"B1":(0,base_value),
                "B2":(.05,vals.get(.05,base_value)), "B3":(.10,vals.get(.10,base_value)),
                "B4":(.05,vals.get(.05,base_value) if row["rivals"]==0 and row["demand"]>row["supply"] else base_value),
                "B5":max(options.items(),key=lambda e:e[1]["margin"]),
                "B6":max(options.items(),key=lambda e:e[1]["hourly"]),
                "B7":max(options.items(),key=lambda e:dynamic(e[1])),
                "B8":max(robust,key=lambda e:e[1]["hourly"],default=(0,base_value)),
                "max_win":max(options.items(),key=lambda e:e[1]["win"]),
                "max_revenue":max(options.items(),key=lambda e:e[1]["revenue"]),
            }
            for policy,(mark,v) in actions.items():
                v=dict(v)
                if policy in ("B7","B8") and (dynamic(v)<0 if policy=="B7" else v["margin"]<0):
                    v={k:0. for k in v}
                    v["seconds"]=retry
                v["submit"]=int(v["price"]>0)
                v["above_ask"]=int(v["price"]>row["ask"])
                v["markup"]=v["price"]/row["ask"]-1 if v["submit"] else 0
                v["failed"]=v["submit"]-v["win"]
                v["search_seconds"]=retry
                v["gain"]=v["margin"]-base_value["margin"]
                perf[policy].append((int(row["driver"]),v))
        for policy, outcomes in perf.items():
            data=[v for _,v in outcomes]
            summed={k:sum(v[k] for v in data) for k in data[0]}
            by_driver=defaultdict(float)
            contexts_by_driver=Counter()
            for driver,v in outcomes:
                by_driver[driver]+=v["gain"]
                contexts_by_driver[driver]+=1
            n=len(data)
            gain=summed["gain"]/n
            clusters=len(by_driver)
            variance=sum((g-gain*contexts_by_driver[d])**2 for d,g in by_driver.items())
            se=math.sqrt(variance*clusters/max(1,clusters-1))/n
            res.append(dict(scenario=name,policy=policy,n=n,logged_contexts=len(candidate),
                submits=summed["submit"]/n,above_ask=summed["above_ask"]/n,average_markup=summed["markup"]/max(1,summed["submit"]),
                p_win=summed["win"]/n,p_done=summed["done"]/n,expected_failures=summed["failed"]/n,
                expected_abort=summed["abort"]/n,revenue_per_context=summed["revenue"]/n,margin_per_context=summed["margin"]/n,
                margin_per_hour=3600*summed["margin"]/summed["seconds"],cycle_seconds=summed["seconds"]/n,
                expected_pickup_km=summed["pickup"]/n,passenger_price_if_done=summed["revenue"]/max(1e-9,summed["done"]),
                fraction_driver_negative_vs_b1=mean(v < -1e-8 for v in by_driver.values()),waiting_proxy_seconds=retry,
                gain_margin_vs_b1=gain,driver_clusters=clusters,
                gain_margin_ci_low=gain-1.96*se,gain_margin_ci_high=gain+1.96*se))
    save("sensitivity_analysis.csv",res)
    save("strategy_comparison.csv",(r for r in res if r["scenario"] in ("moderate","observational")))

    # Feasibility of a binary observational contrast, with trimmed/disjoint strata.
    causal=defaultdict(Counter)
    for r in read("bid_features.csv"):
        r={k:float(v) for k,v in r.items()}
        mark=r["markup"]
        if not (-.001<=mark<=.001 or .05<=mark<=.15): continue
        key=context(r)
        t=int(mark>.001)
        period="train" if r["day"]<=14 else "test" if r["day"]>=18 else "ignore"
        x=causal[key,period]
        x[t]+=1
        x[2+t]+=int(r["win"])
    scores=[]
    weights=defaultdict(list)
    causal_test=Counter()
    for key in totals:
        t=causal[key,"train"]
        h=causal[key,"test"]
        causal_test["total"]+=h[0]+h[1]
        if min(t[0],t[1])<30:
            continue
        p=(t[1]+1)/(t[0]+t[1]+2)
        if not .05<=p<=.95:
            continue
        causal_test["supported"]+=h[0]+h[1]
        mu=[(t[2+i]+1)/(t[i]+2) for i in (0,1)]
        for action in (0,1):
            n=h[action]
            w=1/(p if action else 1-p)
            weights[action].extend([w]*n)
            scores.extend([mu[1]-mu[0]+(1 if action else -1)*w*(1-mu[action])]*h[2+action])
            scores.extend([mu[1]-mu[0]+(1 if action else -1)*w*(0-mu[action])]*(n-h[2+action]))
    result=dict(test_logged_contexts=len(candidate),base_supported_contexts=sum(v[0.]["support"] for v in candidate.values()),
        win_response_median_seconds=lags, factual_shifts_with_logged_bids=len(factual),
        factual_revenue_on_included_bids=sum(v[3] for v in factual.values()),
        causal_diagnostic=dict(causal_test,contrast=mean(scores) if scores else None,
            effective_sample={a:sum(w)**2/sum(x*x for x in w) for a,w in weights.items() if w}))
    (OUT/"evaluation_summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result,flush=True)


if __name__=="__main__":
    main()
