// Estimate newly observed offers over instrumented, same-state feed intervals.
#include <algorithm>
#include <array>
#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <queue>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using namespace std;
using SV=string_view;
int num(SV s) {
    int x=-1;
    auto [end,err]=from_chars(s.data(),s.data()+s.size(),x);
    return err==errc() && end==s.data()+s.size()?x:-1;
}
int stamp(SV s){
    if(s.size()!=19) return -1;
    int y=num(s.substr(0,4)),m=num(s.substr(5,2)),d=num(s.substr(8,2));
    if(y==2026 && m==1) d+=31;
    else if(y!=2025 || m!=12) throw runtime_error("unexpected month");
    return (d-1)*86400+num(s.substr(11,2))*3600+num(s.substr(14,2))*60+num(s.substr(17,2));
}
template<size_t N> void cols(SV s,array<SV,N>& out){
    for(size_t i=0;i+1<N;i++){
        size_t k=s.find(',');
        if(k==SV::npos) throw runtime_error("CSV width");
        out[i]=s.substr(0,k);s.remove_prefix(k+1);
    }
    if(s.find(',')!=SV::npos) throw runtime_error("CSV width");
    out[N-1]=s;
}
bool line_read(istream& f,string& line){
    if(!getline(f,line))return false;
    if(!line.empty() && line.back()=='\r')line.pop_back();
    return true;
}
uint64_t mix(uint64_t x){
    x^=x>>30;x*=0xbf58476d1ce4e5b9ULL;
    x^=x>>27;x*=0x94d049bb133111ebULL;
    return x^(x>>31);
}
int pop(SV& x){
    size_t p=x.find(';');
    int val=num(x.substr(0,p));
    x=p==SV::npos?SV{}:x.substr(p+1);
    return val;
}
struct Order{int at=-1,from=-1,to=-1,dur=-1,dist=-1,price=-1,cancel=-1;};
struct Shift{
    int driver,start,end,last=-1,zone=-1,ctx=-2,episode=-1,last_new=-1;
    vector<pair<int,int>> busy;
    size_t cursor=0;
    unordered_set<int> seen;
};
int pressure(const vector<array<int,2352>>& market,int zone,int t){
    if(t<900 || zone<0 || zone>=int(market.size())) return -1;
    int slot=t/900-1;
    for(int j=0;j<4 && slot-j>=0;++j){
        int v=market[zone][slot-j];
        if(v>=0) return v;
    }
    return -1;
}
int hourband(int t){return (t/3600)%24/4;}
int main(int argc,char** argv){
    if(argc!=3)return 2;
    string data=argv[1],out=argv[2],line;
    ios::sync_with_stdio(false);cin.tie(nullptr);
    unordered_map<int,Shift> shifts;
    priority_queue<pair<int,int>,vector<pair<int,int>>,greater<>> ending;
    ifstream sf(data+"/shifts.csv");line_read(sf,line);
    array<SV,6> sh;
    while(line_read(sf,line)){
        cols(line,sh);
        int sid=num(sh[0]);
        if(mix(sid+202512)%5!=0) continue;
        auto& s=shifts[sid];
        s.driver=num(sh[1]);s.start=stamp(sh[2]);s.end=stamp(sh[3]);
        ending.emplace(s.end+60,sid);
    }
    ofstream cohort(out+"/arrival_cohort.csv");
    cohort<<"shift,driver,start,end\n";
    for(const auto& [sid,s]:shifts)cohort<<sid<<','<<s.driver<<','<<s.start<<','<<s.end<<'\n';
    vector<Order> orders;
    array<SV,11> o;
    ifstream of(data+"/orders.csv");line_read(of,line);
    while(line_read(of,line)){
        cols(line,o);int id=num(o[0]);
        if(id<0)throw runtime_error("invalid order");
        if(size_t(id)>=orders.size())orders.resize(id+1);
        orders[id]={stamp(o[1]),num(o[2]),num(o[3]),num(o[5]),num(o[4]),num(o[6]),stamp(o[10])};
    }
    array<SV,11> b;
    ifstream bf(data+"/bids.csv");line_read(bf,line);
    long long unknown_win=0;
    while(line_read(bf,line)){
        cols(line,b);
        auto itr=shifts.find(num(b[2]));
        int accepted=stamp(b[9]),done=stamp(b[10]),oid=num(b[0]);
        if(itr==shifts.end() || accepted<0)continue;
        if(accepted>itr->second.end)continue;
        if(done<accepted && oid>=0 && size_t(oid)<orders.size())done=orders[oid].cancel;
        if(done<accepted){
            // End is unobserved: censor at acceptance instead of assuming free.
            ++unknown_win;
            done=itr->second.end;
        }
        if(done>accepted)itr->second.busy.emplace_back(accepted,min(done,itr->second.end));
    }
    for(auto& [sid,s]:shifts)sort(s.busy.begin(),s.busy.end());
    vector<array<int,2352>> market(256);
    for(auto& a:market)a.fill(-1);
    array<SV,8> dem;
    ifstream df(data+"/zone_demand.csv");line_read(df,line);
    while(line_read(df,line)){
        cols(line,dem);
        int z=num(dem[0]), ts=stamp(dem[1]),v=num(dem[2]),drivers=num(dem[6]);
        if(z>=0 && z<256 && ts>=0 && ts/900<2352 && drivers>=0 && v>=0){
            double p=double(v)/(1+drivers);
            market[z][ts/900]=p<.4?0:p<1?1:2;
        }
    }
    ofstream intervals(out+"/arrival_intervals.csv"),marks(out+"/arrival_marks.csv"),episodes(out+"/wait_episodes.csv");
    intervals<<"shift,driver,t,zone,band,market,dt,arrivals,suitable\n";
    marks<<"shift,driver,t,zone,band,market,order,price,pickup,ride_s,ride_m,from_zone,to_zone,age\n";
    episodes<<"shift,driver,start,zone,band,market,left,right,event,reason\n";
    auto close=[&](int sid,Shift& s,int at,int left,bool event,const char* reason){
        if(s.episode>=0 && at>s.episode)
            episodes<<sid<<','<<s.driver<<','<<s.episode<<','<<s.zone<<','<<hourband(s.episode)<<','<<s.ctx<<','
                <<(event?left-s.episode:at-s.episode)<<','<<at-s.episode<<','<<event<<','<<reason<<'\n';
        s.episode=-1;
    };
    if(!line_read(cin,line) || line!="shift_id,driver_id,ts,driver_zone,radius_m,order_ids,pickup_m")
        throw runtime_error("unexpected feed");
    array<SV,7> f;
    long long scanned=0,retained=0,duplicates=0,initial=0,opportunities=0,qualified=0,risk=0,busy_rows=0;
    long long malformed=0,late=0;
    while(line_read(cin,line)){
        ++scanned;
        int sid=num(SV(line).substr(0,line.find(',')));
        auto it=shifts.find(sid);
        if(it==shifts.end()) continue;
        cols(line,f);
        auto& s=it->second;
        int timestamp=stamp(f[2]), zone=num(f[3]);
        while(!ending.empty() && ending.top().first<timestamp){
            int id=ending.top().second;ending.pop();
            auto& dead=shifts.at(id);
            if(dead.last>=0)close(id,dead,dead.last,dead.last,false,"end_of_observation");
            unordered_set<int>().swap(dead.seen);
        }
        if(timestamp<s.start || timestamp>s.end || num(f[1])!=s.driver){++late;continue;}
        ++retained;
        if(zone<1){close(sid,s,s.last,s.last,false,"unknown_zone");s.last=-1;continue;}
        int current=pressure(market,zone,timestamp);
        while(s.cursor<s.busy.size() && s.busy[s.cursor].second<=max(0,s.last))++s.cursor;
        bool busy=false,broken_busy=false;
        for(size_t i=s.cursor;i<s.busy.size() && s.busy[i].first<=timestamp;++i){
            if(s.busy[i].first<=timestamp && s.busy[i].second>timestamp)busy=true;
            if(s.last>=0 && s.busy[i].first<timestamp && s.busy[i].second>s.last)broken_busy=true;
        }
        if(s.last>timestamp)throw runtime_error("feed timestamp went backwards");
        bool continuous=s.last>=0 && s.last<timestamp && timestamp-s.last<=45
            && !busy && !broken_busy && s.zone==zone && s.ctx==current && hourband(s.last)==hourband(timestamp);
        if(!continuous && s.last>=0 && timestamp!=s.last)
            close(sid,s,s.last,s.last,false,busy||broken_busy?"busy":(zone!=s.zone?"zone_change":
                  (current!=s.ctx||hourband(s.last)!=hourband(timestamp)?"market_change":"snapshot_gap")));
        if(!continuous && timestamp==s.last && !busy && zone==s.zone && current==s.ctx){
            // Same-second snapshots are unioned into this second for the seen
            // ledger. Their incremental orders cannot be timed separately.
            ++duplicates;
        }
        int k=0,l=0;
        while(!f[5].empty()){
            int oid=pop(f[5]), d=f[6].empty()?-1:pop(f[6]);
            if(oid<0 || d<0 || size_t(oid)>=orders.size()){++malformed;continue;}
            if(!s.seen.insert(oid).second)continue;
            if(!continuous){++initial;continue;}
            const auto& o=orders[oid];
            if(o.at<0 || o.at>timestamp || o.price<=0 || o.dur<=0 || o.from<0 || o.to<0)continue;
            ++k;
            bool suitable=d<=1500 && 3600.0*o.price/max(60.0,o.dur+d*.144)>=600;
            l+=suitable;
            if(mix(uint64_t(sid)*100000003ULL+oid)%24==0)
                marks<<sid<<','<<s.driver<<','<<timestamp<<','<<zone<<','<<hourband(timestamp)<<','<<current<<','<<oid<<','
                  <<o.price<<','<<d<<','<<o.dur<<','<<o.dist<<','<<o.from<<','<<o.to<<','<<timestamp-o.at<<'\n';
        }
        if(busy){++busy_rows;s.last=-1;s.episode=-1;continue;}
        if(continuous){
            risk+=timestamp-s.last;
            opportunities+=k;qualified+=l;
            intervals<<sid<<','<<s.driver<<','<<s.last<<','<<zone<<','<<hourband(timestamp)<<','<<current<<','
                <<timestamp-s.last<<','<<k<<','<<l<<'\n';
            if(s.episode<0)s.episode=s.last;
            if(l>0)close(sid,s,timestamp,s.last,true,"suitable");
        }
        s.last=timestamp;s.zone=zone;s.ctx=current;
        if(s.episode<0)s.episode=timestamp;
    }
    for(auto& [id,s]:shifts)if(s.last>=0)close(id,s,s.last,s.last,false,"end_of_observation");
    ofstream checks(out+"/arrival_extraction.csv");
    checks<<"metric,value\n"<<"scanned,"<<scanned<<"\nretained_snapshots,"<<retained<<"\nselected_shifts,"<<shifts.size()
          <<"\ninitial_or_discontinuous_new_not_timed,"<<initial<<"\nsame_second_snapshots,"<<duplicates
          <<"\nknown_or_assumed_busy_rows,"<<busy_rows<<"\nuntimed_win_end_imputed_to_shift_end,"<<unknown_win
          <<"\nmalformed,"<<malformed<<"\noutside_shift,"<<late<<"\ncontributing_seconds,"<<risk
          <<"\nnew_orders,"<<opportunities<<"\nsuitable_orders,"<<qualified<<'\n';
}
