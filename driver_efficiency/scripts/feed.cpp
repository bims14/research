// Streaming feed audit and choice sets. Timestamps are corpus-local seconds.
#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <memory>
#include <queue>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using namespace std;
using SV = string_view;

int num(SV s) {
    int x = -1;
    auto [p, e] = from_chars(s.data(), s.data() + s.size(), x);
    return e == errc() && p == s.data() + s.size() ? x : -1;
}
int stamp(SV s) {
    if (s.size() != 19 || !s.starts_with("2025-12-")) return -1;
    return (num(s.substr(8,2))-1)*86400 + num(s.substr(11,2))*3600 +
           num(s.substr(14,2))*60 + num(s.substr(17,2));
}
template <size_t N> bool split(SV s, array<SV,N>& out) {
    for (size_t i=0; i<N-1; ++i) {
        size_t j=s.find(',');
        if (j==SV::npos) return false;
        out[i]=s.substr(0,j);
        s.remove_prefix(j+1);
    }
    out[N-1]=s;
    return s.find(',')==SV::npos;
}
bool read_row(istream& in,string& s) {
    if (!getline(in,s)) return false;
    if (!s.empty() && s.back()=='\r') s.pop_back();
    return true;
}
vector<int> list(SV s) {
    vector<int> out;
    if (s.empty()) return out;
    out.reserve(32);
    for (;;) {
        size_t p=s.find(';');
        out.push_back(num(s.substr(0,p)));
        if (p==SV::npos) break;
        s.remove_prefix(p+1);
    }
    return out;
}
struct Order { int created=-1, price=-1, dur=-1, km=-1, from=-1, to=-1; };
struct Candidate { int id, pickup; };
struct Snapshot { int t, zone; vector<Candidate> in; };
struct Bid {
    int t, id, row;
    bool feed;
    shared_ptr<Snapshot> anchor;
};
struct Shift {
    int driver, start, end;
    vector<Bid> bids;
    unordered_set<int> exposures;
    long long snapshots=0, offers=0, uniques=0, first=-1, last=-1;
    int last_bucket=-1, zone=-1, radius=-1;
    bool flushed=false;
};
struct Window { int driver, shift, day, hour, zone, size, outcome, wait; };
using Count = long long;

int main(int argc,char** argv) {
    if (argc!=3) return 2;
    string data=argv[1], out=argv[2], line;
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    array<SV,6> sh;
    unordered_map<int,Shift> shifts;
    priority_queue<pair<int,int>, vector<pair<int,int>>, greater<>> expiries;
    ifstream sf(data+"/shifts.csv"); read_row(sf,line);
    while(read_row(sf,line)) {
        if (!split(line,sh)) throw runtime_error("shift width");
        int id=num(sh[0]);
        Shift x{num(sh[1]),stamp(sh[2]),stamp(sh[3])};
        expiries.emplace(x.end+3600,id);
        shifts.emplace(id,move(x));
    }
    array<SV,11> o;
    vector<Order> orders;
    ifstream of(data+"/orders.csv"); read_row(of,line);
    while(read_row(of,line)){
        if (!split(line,o)) throw runtime_error("order width");
        int id=num(o[0]);
        if (id<0) throw runtime_error("order ID");
        if ((size_t)id>=orders.size()) orders.resize(id+1);
        orders[id]={stamp(o[1]),num(o[6]),num(o[5]),num(o[4]),num(o[2]),num(o[3])};
    }
    array<SV,11> b;
    ifstream bf(data+"/bids.csv"); read_row(bf,line);
    int brow=0;
    while(read_row(bf,line)){
        ++brow;
        if (!split(line,b)) throw runtime_error("bid width");
        auto s=shifts.find(num(b[2]));
        int t=stamp(b[3]);
        if(s!=shifts.end() && s->second.driver==num(b[1]) && t>=s->second.start && t<=s->second.end)
            s->second.bids.push_back({t,num(b[0]),brow,b[4]=="feed",{}});
    }
    for (auto& [id,s]:shifts)
        stable_sort(s.bids.begin(),s.bids.end(),[](const Bid& a,const Bid& b){return a.t<b.t;});
    if (!read_row(cin,line) || line!="shift_id,driver_id,ts,driver_zone,radius_m,order_ids,pickup_m")
        throw runtime_error("unexpected feed header");
    array<SV,7> f;
    array<Count,7> missing{};
    map<int,unordered_set<uint64_t>> seen;
    map<int,Count> sizehist, radius_hist, pickup_hist;
    unordered_map<int,Count> daycounts, zonedays;
    Count observed=0,badwidth=0,mismatch=0,dup=0,orphan=0,outside=0, unknown=0, precreated=0, badpickup=0, multi=0;
    Count prior=-1,inverted=0,crossday=0,late=0,offers=0,same_list_id=0;
    int first=-1,last=-1,latest_day=-1;
    ofstream wf(out+"/feed_windows.csv");
    wf<<"driver_id,shift_id,day,hour,zone,feed_size,bid_30s,wait_s\n";
    vector<int> existing;
    while(read_row(cin,line)){
        ++observed;
        if(!split(line,f)){++badwidth;continue;}
        for(size_t i=0;i<f.size();i++) missing[i]+=f[i].empty();
        int t=stamp(f[2]), day=t/86400;
        if(t<0) throw runtime_error("unparseable feed timestamp");
        if(first<0 || t<first) first=t;
        last=max(last,t);
        inverted+=t<prior; crossday+=(prior>=0 && day<prior/86400); prior=t;
        if (day>latest_day) {
            latest_day=day;
            while (!seen.empty() && seen.begin()->first<day-1) seen.erase(seen.begin());
        }
        // The corpus is audited for cross-date reversals; ledger keeps two days.
        if (day<latest_day-1) ++late;
        else if (!seen[day].insert(hash<string_view>{}(line)).second) {++dup; continue;}
        ++daycounts[day];
        auto ids=list(f[5]), pickups=list(f[6]);
        ++sizehist[ids.size()];
        ++radius_hist[num(f[4])];
        if(ids.size()!=pickups.size()) {++mismatch; continue;}
        multi+=ids.size()>1;
        int sid=num(f[0]),driver=num(f[1]);
        auto it=shifts.find(sid);
        auto ptr=it!=shifts.end()?&it->second:nullptr;
        if (!ptr || ptr->driver!=driver) {++orphan;ptr=nullptr;}
        else if(t<ptr->start || t>ptr->end) {++outside;ptr=nullptr;}
        while(!expiries.empty() && expiries.top().first<t) {
            auto& expired=shifts.at(expiries.top().second);
            expired.uniques=expired.exposures.size();
            unordered_set<int>().swap(expired.exposures);
            expired.flushed=true;
            expiries.pop();
        }
        if (ptr && ptr->flushed) throw runtime_error("late feed beyond retention horizon");
        vector<Candidate> candidates;
        candidates.reserve(ids.size());
        existing.clear();
        for(size_t i=0;i<ids.size();++i){
            int id=ids[i], km=pickups[i];
            ++offers;
            if(km<0) ++badpickup;
            else ++pickup_hist[km/500];
            if(id<0 || (size_t)id>=orders.size() || orders[id].created<0){++unknown;continue;}
            if (orders[id].created>t){++precreated;continue;}
            existing.push_back(id);
            if(km>=0) candidates.push_back({id,km});
            if(ptr) ptr->exposures.insert(id);
        }
        sort(existing.begin(),existing.end());
        same_list_id+=existing.end()-unique(existing.begin(),existing.end());
        if (!ptr) continue;
        auto& s=*ptr;
        int z=num(f[3]);
        if(s.first<0 || t<s.first) {s.first=t;s.zone=z;s.radius=num(f[4]);}
        s.last=max<long long>(s.last,t);
        ++s.snapshots; s.offers+=ids.size();
        auto lb=lower_bound(s.bids.begin(),s.bids.end(),t,[](const Bid& b,int t){return b.t<t;});
        // First observed snapshot per fixed 30-second bucket. Outcome is a later
        // feed bid within the same bucket (windows cannot double-count a bid).
        if(t/30>s.last_bucket){
            s.last_bucket=t/30;
            auto chosen=find_if(lb,s.bids.end(),[&](const Bid& b){return b.t>=t/30*30+30 || b.feed;});
            bool did=chosen!=s.bids.end() && chosen->t<t/30*30+30;
            wf<<driver<<','<<sid<<','<<day<<','<<(t/3600)%24<<','<<z<<','<<ids.size()<<','<<did<<','<<(did?chosen->t-t:-1)<<'\n';
        }
        shared_ptr<Snapshot> current;
        for(auto at=lb;at!=s.bids.end() && at->t-t<=120;++at){
            if(at->anchor && at->anchor->t>=t) continue;
            if(!current) current=make_shared<Snapshot>(Snapshot{t,z,move(candidates)});
            at->anchor=current;
        }
        if (observed%1000000==0) cerr<<"feed rows: "<<observed<<'\n';
    }
    ofstream mf(out+"/feed_shift.csv"), choice(out+"/choice_sets.csv"), aa(out+"/feed_audit.csv"), hh(out+"/feed_size.csv"), limits(out+"/feed_histograms.csv");
    mf<<"shift_id,driver_id,snapshots,offers,unique_orders,first_feed,last_feed,first_zone,radius_m\n";
    choice<<"bid_id,shift_id,driver_id,bid_ts,source,snapshot_ts,zone,order_id,pickup_m,selected\n";
    for (auto& [id,s]:shifts) {
        if (s.snapshots>0) mf<<id<<','<<s.driver<<','<<s.snapshots<<','<<s.offers<<','<<(s.flushed?s.uniques:s.exposures.size())<<','<<s.first<<','<<s.last<<','<<s.zone<<','<<s.radius<<'\n';
        for(auto& bid:s.bids) if(bid.anchor) {
            bool logged=false;
            unordered_set<int> used;
            for(const auto& o:bid.anchor->in) {
                if(!used.insert(o.id).second) continue;
                bool selected=o.id==bid.id; logged|=selected;
                choice<<bid.row<<','<<id<<','<<s.driver<<','<<bid.t<<','<<(bid.feed?"feed":"smartnotif")<<','<<bid.anchor->t<<','<<bid.anchor->zone<<','<<o.id<<','<<o.pickup<<','<<selected<<'\n';
            }
            if(!logged) choice<<bid.row<<','<<id<<','<<s.driver<<','<<bid.t<<','<<(bid.feed?"feed":"smartnotif")<<','<<bid.anchor->t<<','<<bid.anchor->zone<<","<<bid.id<<",-1,1\n";
        }
    }
    aa<<"metric,value\n"
      <<"rows,"<<observed<<"\ncolumns,7\nwidth_errors,"<<badwidth<<"\nlength_mismatch,"<<mismatch
      <<"\nfull_duplicate_hash,"<<dup<<"\nmissing_shift_or_driver,"<<orphan<<"\noutside_shift,"<<outside
      <<"\nunknown_order_exposures,"<<unknown<<"\nprecreation_exposures,"<<precreated<<"\nmissing_or_invalid_pickup,"<<badpickup
      <<"\nmultichoice_snapshots,"<<multi<<"\nglobal_timestamp_inversions,"<<inverted<<"\ncross_date_inversions,"<<crossday
      <<"\nbeyond_duplicate_window,"<<late<<"\norder_exposures,"<<offers<<"\nduplicate_ids_in_lists,"<<same_list_id<<"\nfirst_ts,"<<first<<"\nlast_ts,"<<last<<'\n';
    const char* cols[]={"shift_id","driver_id","ts","driver_zone","radius_m","order_ids","pickup_m"};
    for(size_t i=0;i<7;i++) aa<<"missing_"<<cols[i]<<','<<missing[i]<<'\n';
    hh<<"feed_size,snapshots\n";
    for(auto [k,n]:sizehist) hh<<k<<','<<n<<'\n';
    limits<<"field,bin,n\n";
    for(auto [k,n]:radius_hist) limits<<"radius_m,"<<k<<','<<n<<'\n';
    for(auto [k,n]:pickup_hist) limits<<"pickup_500m,"<<k<<','<<n<<'\n';
    for(auto [k,n]:daycounts) limits<<"day,"<<k<<','<<n<<'\n';
}
