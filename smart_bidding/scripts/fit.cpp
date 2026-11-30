// CPU-only models for the retrospective benchmark. No external ML libraries.
#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <memory>
#include <numeric>
#include <random>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

using namespace std;

struct Data {
    vector<string> names;
    unordered_map<string,int> col;
    vector<vector<float>> rows;
    explicit Data(const string& path) {
        ifstream file(path);
        string line, field;
        if (!getline(file,line)) throw runtime_error("Could not read " + path);
        if (line.back()=='\r') line.pop_back();
        istringstream head(line);
        while (getline(head,field,',')) { col[field]=names.size(); names.push_back(field); }
        while (getline(file,line)) {
            const char* p=line.c_str();
            vector<float> row;
            for (size_t i=0;i<names.size();++i) {
                char* end;
                row.push_back(strtof(p,&end));
                if (p==end) throw runtime_error("Invalid numeric feature");
                p=end+1;
            }
            rows.push_back(move(row));
        }
    }
    int field(const string& key) const { return col.at(key); }
};

double logistic(double x) {
    return 1/(1+exp(-clamp(x,-35.,35.)));
}
double logit(double p) {
    p=clamp(p,1e-8,1-1e-8);
    return log(p/(1-p));
}
struct Split {
    vector<int> train, calibrate, validation, test;
};
Split split(const Data& data, bool done) {
    Split tracks;
    for (int i=0;i<int(data.rows.size());++i) {
        if (done && data.rows[i][data.field("win")]==0) continue;
        int day=data.rows[i][data.field("day")];
        (day<=14?tracks.train:day<=16?tracks.calibrate:day==17?tracks.validation:tracks.test).push_back(i);
    }
    return tracks;
}
using Sparse=vector<pair<int,float>>;
Sparse basis(const vector<float>& x, const vector<string>& features, int shape) {
    Sparse v{{0,1}};
    bool marketAvailable=true;
    for (int i=0;i<int(x.size());++i) {
        const auto& name=features[i];
        int base=1+i*65;
        if (name=="hour" || name=="dow" || name=="origin" || name=="dest" || name=="source" || name=="wave") {
            v.emplace_back(base+clamp(int(x[i]),0,63),1);
            continue;
        }
        if (name=="demand") marketAvailable=x[i]>=0;
        if (x[i]<0 && name!="markup" && name!="driver_prior") {
            v.emplace_back(base+1,1);
            continue;
        }
        double scale=1;
        if (name=="km" || name=="trip") scale=10;
        if (name=="rivals" || name=="pickup" || name=="rival_pick" || name=="age" || name=="zone_km") scale=3;
        if (name=="feed_size" || name=="supply" || name=="demand") scale=20;
        if (name=="alternative") scale=1000;
        if (name=="ask" || name=="rec") scale=350;
        double z=clamp(x[i]/scale,-2.,8.);
        if (name=="supply" && !marketAvailable) z=0;
        v.emplace_back(base,float(z));
        if (shape) for (int j=0;j<4;++j)
            v.emplace_back(base+2+j,float(max(0., z - (.25 * (1<<j)))));
    }
    if (shape==2) {
        int base=1+x.size()*65;
        float markup=clamp(x[0],-2.f,5.f);
        float pickup=clamp(x[6],0.f,12.f)/3;
        float rivals=x[12]>0;
        v.emplace_back(base,markup*pickup);
        v.emplace_back(base+1,markup*rivals);
        v.emplace_back(base+2,markup*x[1]);
        v.emplace_back(base+3,float(max(0.f,markup-.15f))*pickup);
    }
    return v;
}
using Matrix=vector<vector<float>>;
struct Estimator {
    bool binary;
    explicit Estimator(bool b):binary(b){}
    virtual ~Estimator()=default;
    virtual double raw(const vector<float>& v) const=0;
    virtual void save(ostream& out) const=0;
    double predict(const vector<float>& v) const {return binary?logistic(raw(v)):raw(v);}
};

struct Additive:Estimator {
    vector<string> features;
    vector<double> weights;
    int shape;
    Additive(bool b,int shape_,const vector<string>& names,const Matrix& x,const vector<float>& y,vector<int> train):
        Estimator(b),features(names),weights(1+names.size()*65+(shape_==2?4:0)),shape(shape_) {
        vector<double> accum(weights.size(),1.);
        double avg=accumulate(train.begin(),train.end(),0.,[&](double s,int i){return s+y[i];})/train.size();
        weights[0]=b?logit(avg):avg;
        mt19937 gen(921);
        shuffle(train.begin(),train.end(),gen);
        vector<Sparse> basisTrain;
        for(int i:train) basisTrain.push_back(basis(x[i],features,shape));
        // AdaGrad on standardized inputs. For regression y is in units of 300 ₽.
        for(int epoch=0;epoch<16;++epoch){
            for(size_t row=0;row<train.size();++row) {
                double score=0.;
                for(auto [i,val]:basisTrain[row]) score+=weights[i]*val;
                double d=(b?logistic(score):score)-y[train[row]];
                for(auto [i,val]:basisTrain[row]){
                    double gradient=d*val+0.00005*weights[i];
                    accum[i]+=gradient*gradient;
                    weights[i]-=.08*gradient/sqrt(accum[i]);
                }
            }
        }
    }
    double raw(const vector<float>& v) const override {
        double total=0.;
        for(auto [i,z]:basis(v,features,shape)) total+=weights[i]*z;
        return total;
    }
    void save(ostream& out) const override {
        out<< "basis " << shape << '\n';
        for(double value:weights)out<<value<<' ';
        out<<'\n';
    }
};

struct Bin { double g=0,h=0; int n=0; };
struct Branch {int feature=-1; float cut=0; double leaf=0;};
struct Tree {Branch root,left,right; double farLeft=0,farRight=0;};

struct Boost:Estimator {
    double initial;
    vector<vector<float>> cuts;
    vector<Tree> trees;
    bool monotone;
    Boost(bool b,bool mono,const Matrix& x,const vector<float>& y,vector<int> train):
        Estimator(b),cuts(x[0].size()),monotone(mono) {
        mt19937 gen(801);
        shuffle(train.begin(),train.end(),gen);
        if(train.size()>65000)train.resize(65000);
        initial=accumulate(train.begin(),train.end(),0.,[&](double s,int i){return s+y[i];})/train.size();
        if(binary)initial=logit(initial);
        vector<vector<unsigned char>> codes(train.size(),vector<unsigned char>(cuts.size()));
        for(int f=0;f<int(cuts.size());++f){
            vector<float> vals;
            for(int i:train) vals.push_back(x[i][f]);
            sort(vals.begin(),vals.end());
            for(int q=1;q<32;++q) {
                float a=vals[vals.size()*q/32];
                if((cuts[f].empty()||cuts[f].back()!=a)&&a>vals.front())cuts[f].push_back(a);
            }
            for(size_t i=0;i<train.size();++i)
                codes[i][f]=upper_bound(cuts[f].begin(),cuts[f].end(),x[train[i]][f])-cuts[f].begin();
        }
        vector<int> all(train.size());
        iota(all.begin(),all.end(),0);
        vector<double> g(train.size()), h(train.size()), score(train.size(),initial);
        struct Candidate {Branch split; double low=0,high=0;};
        auto choose=[&](const vector<int>& idx){
            Candidate best;
            double totalG=0,totalH=0,bestGain=0;
            for(int i:idx){totalG+=g[i];totalH+=h[i];}
            best.split.leaf=totalG/(2+totalH);
            vector<Bin> histogram(32);
            for(int f=0;f<int(cuts.size());++f){
                fill(histogram.begin(),histogram.end(),Bin{});
                for(int i:idx){auto& z=histogram[codes[i][f]];z.g+=g[i];z.h+=h[i];++z.n;}
                Bin left;
                for(int k=0;k<int(cuts[f].size());++k){
                    left.g+=histogram[k].g;left.h+=histogram[k].h;left.n+=histogram[k].n;
                    if(left.n<80||idx.size()-left.n<80)continue;
                    double rg=totalG-left.g,rh=totalH-left.h;
                    double l=left.g/(left.h+2),r=rg/(rh+2);
                    if(monotone&&f==0&&r>l)continue;
                    double gain=left.g*l+rg*r-totalG*best.split.leaf;
                    if(gain>bestGain){bestGain=gain;best.split.feature=f;best.split.cut=cuts[f][k];best.low=l;best.high=r;}
                }
            }
            return best;
        };
        for(int round=0;round<95;++round){
            for(size_t i=0;i<train.size();++i){
                double p=binary?logistic(score[i]):score[i];
                g[i]=y[train[i]]-p;h[i]=binary?p*(1-p):1.;
            }
            auto root=choose(all);
            if(root.split.feature<0)break;
            Tree tree{root.split,{-1,0,root.low},{-1,0,root.high}};
            if(!monotone){
                vector<int> left,right;
                for(size_t i=0;i<train.size();++i)
                    (x[train[i]][tree.root.feature]<tree.root.cut?left:right).push_back(i);
                auto a=choose(left),b2=choose(right);
                tree.left=a.split;tree.right=b2.split;
                if(tree.left.feature>=0){tree.left.leaf=a.low;tree.farLeft=a.high;}
                if(tree.right.feature>=0){tree.right.leaf=b2.low;tree.farRight=b2.high;}
            }
            for(size_t i=0;i<train.size();++i)score[i]+=.10*value(tree,x[train[i]]);
            trees.push_back(tree);
        }
    }
    static double value(const Tree& t,const vector<float>& x){
        bool low=x[t.root.feature]<t.root.cut;
        const Branch& next=low?t.left:t.right;
        return next.feature>=0 && x[next.feature]>=next.cut ? (low?t.farLeft:t.farRight) : next.leaf;
    }
    double raw(const vector<float>& x) const override {
        double s=initial;
        for(const auto& t:trees)s+=.10*value(t,x);
        return s;
    }
    void save(ostream& out) const override {
        out<<"trees "<<initial<<' '<<trees.size()<<'\n';
        for(auto t:trees)out<<t.root.feature<<' '<<t.root.cut<<' '<<t.left.feature<<' '<<t.left.cut<<' '<<t.left.leaf<<' '<<t.farLeft
          <<' '<<t.right.feature<<' '<<t.right.cut<<' '<<t.right.leaf<<' '<<t.farRight<<'\n';
    }
};

struct Empirical:Estimator {
    using Counts=pair<int,double>;
    map<int,Counts> contexts;
    static int bucket(double x, initializer_list<double> limits){
        return count_if(limits.begin(),limits.end(),[&](double v){return x>v;});
    }
    // markup, source, ask, pickup, and strictly earlier observed competition.
    static vector<int> keys(const vector<float>& x){
        int m=bucket(x[0],{-.001,.001,.075,.15,.23}),s=x[1];
        int p=bucket(x[2],{200,400}),d=bucket(x[6],{.5,1.5,3}),r=x[12]>0;
        return {-1,m,10+m*2+s,100+m*8+s*4+d,200+m*48+s*24+d*6+p*2+r};
    }
    Empirical(const Matrix& x,const vector<float>& y,const vector<int>& train):Estimator(true){
        for(int i:train)for(int k:keys(x[i])){
            auto& a=contexts[k];++a.first;a.second+=y[i];
        }
    }
    double raw(const vector<float>& x) const override {
        double p=contexts.at(-1).second/contexts.at(-1).first;
        for(int k:keys(x)) if(k>=0&&contexts.contains(k)){
            auto [n,y]=contexts.at(k);p=(y+45*p)/(n+45);
        }
        return logit(p);
    }
    void save(ostream& out) const override {
        for(auto [k,z]:contexts)out<<k<<' '<<z.first<<' '<<z.second<<'\n';
    }
};

struct Calibration {
    double intercept=0,slope=1;
    double predict(double x)const{return logistic(intercept+slope*x);}
};
Calibration fitCalibration(const Estimator& model,const Matrix& x,const vector<float>& y,const vector<int>& idx){
    vector<double> raw;for(int i:idx)raw.push_back(model.raw(x[i]));
    Calibration c;
    for(int it=0;it<12;++it){
        double a=1,b=0,d=1,g0=0,g1=0;
        for(size_t j=0;j<idx.size();++j){
            double p=c.predict(raw[j]),w=p*(1-p),g=y[idx[j]]-p;
            a+=w;b+=w*raw[j];d+=w*raw[j]*raw[j];g0+=g;g1+=g*raw[j];
        }
        double det=a*d-b*b;
        c.intercept+=clamp((d*g0-b*g1)/det,-1.,1.);
        c.slope=max(.001,c.slope+clamp((a*g1-b*g0)/det,-.5,.5));
    }
    return c;
}

double metrics(ostream& out,const string& task,const string& name,const string& period,
               const Estimator& model,const Matrix& x,const vector<float>& y,const vector<int>& idx,Calibration c) {
    double tot=0,loss=0,sq=0,err=0,cal[10][2]={};
    vector<pair<double,int>> predictions;
    for(int i:idx){
        double v=model.binary?c.predict(model.raw(x[i])):model.raw(x[i]);
        double diff=v-y[i];
        if(model.binary){
            double p=clamp(v,1e-8,1-1e-8);
            loss-=y[i]?log(p):log(1-p);
            int bucket=min(9,int(p*10));
            cal[bucket][0]+=diff;
            predictions.emplace_back(p,y[i]);
        }
        sq+=diff*diff;err+=abs(diff);tot+=y[i];
    }
    out<<task<<','<<name<<','<<period<<','<<idx.size()<<',';
    if(!model.binary){out<<err*300/idx.size()<<','<<sqrt(sq/idx.size())*300<<"\n";return err/idx.size();}
    sort(predictions.begin(),predictions.end(),greater<>());
    double ap=0,tp=0,seen=0,e=0;
    for(size_t i=0;i<predictions.size();){
        size_t j=i;int positives=0;
        while(j<predictions.size()&&predictions[j].first==predictions[i].first){positives+=predictions[j].second;++j;}
        tp+=positives;seen+=j-i;ap+=positives*tp/seen/tot;i=j;
    }
    for(auto& v:cal)e+=abs(v[0]);
    out<<loss/idx.size()<<','<<sq/idx.size()<<','<<ap<<','<<e/idx.size()<<','<<tot/idx.size()<<'\n';
    return loss/idx.size();
}

struct Selected {unique_ptr<Estimator> model; Calibration calibration; string name;};
Selected trainTask(const string& task,const Data& data,const Matrix& x,const vector<string>& names,const Split& tracks,
                   ostream& out,const string& resultDir){
    const bool binary=task!="recommended_price";
    int column=data.field(binary?task:"target");
    vector<float> y;
    for(auto& row:data.rows)y.push_back(row[column]/(binary?1:300.f));
    double best=1e100;
    Selected winner;
    auto tryModel=[&](const string& name,unique_ptr<Estimator> model){
        Calibration calibration;
        if(binary)calibration=fitCalibration(*model,x,y,tracks.calibrate);
        double score=metrics(out,task,name,"validation",*model,x,y,tracks.validation,calibration);
        metrics(out,task,name,"diagnostic_test",*model,x,y,tracks.test,calibration);
        out.flush();
        if(score<best){best=score;winner={move(model),calibration,name};}
        ofstream saved(resultDir+"/models/"+task+"_"+name+".txt");
        saved<<setprecision(15)<<name<<' '<<calibration.intercept<<' '<<calibration.slope<<'\n';
        for(auto& n:names)saved<<n<<' ';
        saved<<'\n';
        (model?model.get():winner.model.get())->save(saved);
        cerr<<task<<' '<<name<<" validation "<<score<<'\n';
    };
    if(binary)tryModel("empirical",make_unique<Empirical>(x,y,tracks.train));
    tryModel(binary?"logistic":"linear",make_unique<Additive>(binary,false,names,x,y,tracks.train));
    tryModel("gam",make_unique<Additive>(binary,true,names,x,y,tracks.train));
    if(task=="win")tryModel("gam_interactions",make_unique<Additive>(true,2,names,x,y,tracks.train));
    tryModel("boosting",make_unique<Boost>(binary,false,x,y,tracks.train));
    if(task=="win") tryModel("monotonic_boosting",make_unique<Boost>(true,true,x,y,tracks.train));
    return winner;
}

Matrix matrix(const Data& data,const vector<string>& columns) {
    vector<int> indices;for(auto& name:columns)indices.push_back(data.field(name));
    Matrix x; x.reserve(data.rows.size());
    for(auto& row:data.rows){
        vector<float> features;features.reserve(indices.size());
        for(int idx:indices)features.push_back(row[idx]);
        x.push_back(move(features));
    }
    return x;
}

int main(int argc,char** argv){
    if(argc!=3)return 2;
    string work=argv[1],out=argv[2];
    const vector<string> priceFeatures={"km","trip","hour","dow","origin","dest","demand","supply"};
    {
        Data data(work+"/price_features.csv");
        auto split_=split(data,false);
        ofstream metricsFile(out+"/price_model_metrics.csv");
        metricsFile<<"task,model,period,n,mae_rub,rmse_rub\n";
        trainTask("recommended_price",data,matrix(data,priceFeatures),priceFeatures,split_,metricsFile,out);
        auto geometry=vector<string>{"km","trip","hour","dow","origin","dest"};
        auto x=matrix(data,geometry);
        vector<float> y;for(auto& row:data.rows)y.push_back(row[data.field("target")]/300.f);
        Additive g(false,true,geometry,x,y,split_.train);
        metrics(metricsFile,"recommended_price","gam_without_market","validation",g,x,y,split_.validation,{});
        metrics(metricsFile,"recommended_price","gam_without_market","diagnostic_test",g,x,y,split_.test,{});
    }
    Data data(work+"/bid_features.csv");
    vector<string> bidFeatures={"markup","source","ask","rec","km","trip","pickup","age","elapsed","origin","dest",
        "rival_min","rivals","rival_median","rival_pick","zone_km","feed_size","alternative","wave","driver_prior",
        "hour","dow","demand","supply"};
    auto x=matrix(data,bidFeatures);
    ofstream stats(out+"/bid_probability_metrics.csv");
    stats<<"task,model,period,n,log_loss,brier,pr_auc,ece,base_rate\n";
    auto tracks=split(data,false);
    auto win=trainTask("win",data,x,bidFeatures,tracks,stats,out);
    auto done=trainTask("done",data,x,bidFeatures,split(data,true),stats,out);
    ofstream selection(out+"/models/selection.csv");
    selection<<"task,model,selection\nwin,"<<win.name<<",validation_log_loss\ndone,"<<done.name<<",validation_log_loss\n";
    ofstream predictions(work+"/candidate_predictions.csv");
    predictions<<"bid_id,actual_bid,requested_markup,candidate,p_win,p_done\n"<<setprecision(12);
    for(int i:tracks.test){
        const auto& r=data.rows[i];
        int id=r[data.field("bid_id")]; if(id%11!=0)continue;
        double ask=r[data.field("ask")],actual=r[data.field("bid")];
        auto v=x[i];
        for(double markup:{-1.,0.,.025,.05,.075,.1,.125,.15,.2,.25,.3}){
            // Research grid follows the observed 10-ruble lattice. Product
            // eligibility comes from the actual client, never from this grid.
            double bid=markup<0?actual:10*ceil(ask*(1+markup)/10-1e-9);
            v[0]=bid/ask-1;
            predictions<<id<<','<<actual<<','<<markup<<','<<bid<<','
                <<win.calibration.predict(win.model->raw(v))<<','<<done.calibration.predict(done.model->raw(v))<<'\n';
        }
    }
}
