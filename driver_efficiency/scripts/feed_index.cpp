// One pass over the original extracted file for distinct market exposure and byte index.
#include <charconv>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
using namespace std;

int num(string_view s) {
  int x=-1; auto [p,ec]=from_chars(s.data(),s.data()+s.size(),x);
  return ec==errc() && p==s.data()+s.size()?x:-1;
}
int main(int argc,char** argv) {
  if (argc!=2) return 2;
  ifstream f(argv[1],ios::binary);
  string line;
  if (!getline(f,line)) return 2;
  long long offset=line.size()+1,count=0,tokens=0;
  int lastday=0;
  vector<bool> orders(2700000);
  cout<<"day,byte_offset,first_data_row\n";
  while(getline(f,line)) {
    string_view v(line);
    for(int i=0;i<2;i++) {
      auto p=v.find(',');
      if (p==string_view::npos) throw runtime_error("invalid feed row");
      v.remove_prefix(p+1);
    }
    int day=num(v.substr(8,2));
    if (day!=lastday) {
      if (day<lastday || day<=0) throw runtime_error("feed date order is not monotone");
      lastday=day;
      cout<<day<<','<<offset<<','<<count+1<<'\n';
      cerr<<"feed date indexed: "<<day<<'\n';
    }
    for(int i=0;i<3;i++) v.remove_prefix(v.find(',')+1);
    v=v.substr(0,v.find(','));
    while(!v.empty()){
      auto sep=v.find(';');
      int id=num(v.substr(0,sep));
      if(id<0) throw runtime_error("invalid exposed order ID");
      if((size_t)id>=orders.size()) orders.resize(id+1);
      orders[id]=true;
      ++tokens;
      if(sep==string_view::npos) break;
      v.remove_prefix(sep+1);
    }
    offset+=line.size()+!f.eof();
    ++count;
  }
  long long distinct=0;
  for(bool value:orders) distinct+=value;
  cout<<"summary,"<<offset<<','<<count<<'\n'
      <<"distinct_order_ids,"<<distinct<<','<<tokens<<'\n';
}
