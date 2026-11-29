#include <charconv>
#include <fstream>
#include <iostream>
#include <string_view>
#include <vector>
#include <unordered_set>
using namespace std;
int number(string_view s){
    int n=-1;auto [p,e]=from_chars(s.data(),s.data()+s.size(),n);
    return e==errc() && p==s.data()+s.size()?n:-1;
}
int main(int argc,char**argv){
    if(argc!=2)return 2;
    ios::sync_with_stdio(false);cin.tie(nullptr);
    string root=argv[1],line;
    ifstream cohort(root+"/cohort.csv");
    unordered_set<int> selected;
    getline(cohort,line);
    while(getline(cohort,line))selected.insert(number(string_view(line).substr(0,line.find(','))));
    if(!getline(cin,line))return 2;
    cout<<line<<'\n';
    vector<int> first(2500000,-1),last(2500000,-1),last_train(2500000,-1);
    long long count=0,retained=0;
    while(getline(cin,line)){
        ++count;
        string_view v(line);
        auto end=v.find(',');
        int id=number(v.substr(0,end));
        if(selected.contains(id)){cout<<line<<'\n';++retained;}
        v.remove_prefix(end+1);v.remove_prefix(v.find(',')+1);
        if(v.size()<20)return 3;
        int date=number(v.substr(8,2)),h=number(v.substr(11,2)),m=number(v.substr(14,2)),s=number(v.substr(17,2));
        const int time=(date-1)*86400+h*3600+m*60+s;
        for(int i=0;i<3;i++)v.remove_prefix(v.find(',')+1);
        v=v.substr(0,v.find(','));
        while(!v.empty()){
            size_t p=v.find(';');
            int order=number(v.substr(0,p));
            if(order<0)return 4;
            if(size_t(order)>=first.size()){first.resize(order+1,-1);last.resize(order+1,-1);last_train.resize(order+1,-1);}
            if(first[order]<0)first[order]=time;
            last[order]=time;
            if(time<14*86400)last_train[order]=time;
            if(p==string_view::npos)break;
            v.remove_prefix(p+1);
        }
    }
    ofstream exposures(root+"/order_visibility.csv");
    exposures<<"order_id,first,last,last_train\n";
    for(size_t id=0;id<first.size();id++)if(first[id]>=0)exposures<<id<<','<<first[id]<<','<<last[id]<<','<<last_train[id]<<'\n';
    cerr<<"feed rows "<<count<<", cohort rows "<<retained<<'\n';
}
