// Read raw feed once, retain the latest strictly earlier snapshot for each bid.
#include <algorithm>
#include <charconv>
#include <cmath>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

using namespace std;

int number(string_view field) {
    int result = 0;
    auto [ptr, ec] = from_chars(field.data(), field.data() + field.size(), result);
    if (ec != errc() || ptr != field.data() + field.size()) throw runtime_error("unexpected integer");
    return result;
}

vector<string_view> fields(string_view row, char delimiter) {
    vector<string_view> result;
    while (true) {
        size_t end = row.find(delimiter);
        result.push_back(row.substr(0, end));
        if (end == string_view::npos) return result;
        row.remove_prefix(end + 1);
    }
}

int seconds(string_view value) {
    return (number(value.substr(8, 2)) - 1) * 86400 +
           number(value.substr(11, 2)) * 3600 +
           number(value.substr(14, 2)) * 60 + number(value.substr(17, 2));
}

struct Bid { int id, order, time; };
struct Order { int price, duration, created; };
struct Feed {
    vector<Bid> bids;
    size_t next = 0;
    int time = -1, radius = 0;
    string zone;
    vector<pair<int, int>> offers;
};

void finish(Feed& context, int time, const unordered_map<int, Order>& orders) {
    while (context.next < context.bids.size() && context.bids[context.next].time <= time) {
        auto bid = context.bids[context.next++];
        if (context.time < 0 || bid.time - context.time > 60) continue;
        int linked = 0;
        double best = 0.;
        for (auto [id, pickup] : context.offers) {
            if (id == bid.order) {
                linked = 1;
                continue;
            }
            auto order = orders.find(id);
            if (order == orders.end() || order->second.created > context.time) continue;
            double cycle = max(60., order->second.duration + pickup * 3.6 / 25.);
            best = max(best, order->second.price * 3600. / cycle);
        }
        cout << bid.id << ',' << bid.time-context.time << ',' << context.zone << ','
             << context.radius << ',' << context.offers.size() << ',' << linked << ',' << best << '\n';
    }
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    string line;
    unordered_map<int, Feed> contexts;
    unordered_map<int, Order> orders;
    ifstream bids(argv[1]), orderInput(argv[2]);
    getline(bids, line);
    int bidId = 0;
    while (getline(bids, line)) {
        auto f = fields(line, ',');
        contexts[number(f[2])].bids.push_back({++bidId, number(f[0]), seconds(f[3])});
    }
    for (auto& [shift, context] : contexts)
        stable_sort(context.bids.begin(), context.bids.end(), [](Bid a, Bid b) { return a.time < b.time; });
    getline(orderInput, line);
    while (getline(orderInput, line)) {
        auto f = fields(line, ',');
        orders.emplace(number(f[0]), Order{number(f[6]), number(f[5]), seconds(f[1])});
    }
    getline(cin, line);
    cout << "bid_id,feed_age,driver_zone,radius,feed_size,order_in_feed,alternative_rph\n";
    int prior = -1;
    long long frames = 0;
    while (getline(cin, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        ++frames;
        auto f = fields(line, ',');
        int time = seconds(f[2]);
        if (time < prior) throw runtime_error("feed is not time ordered");
        prior = time;
        auto found = contexts.find(number(f[0]));
        if (found == contexts.end()) continue;
        auto& context = found->second;
        finish(context, time, orders);
        if (context.next == context.bids.size()) continue;
        context.time = time;
        context.zone = f[3];
        context.radius = number(f[4]);
        context.offers.clear();
        if (f[5].empty() && f[6].empty()) continue;
        auto ids = fields(f[5], ';');
        auto pickups = fields(f[6], ';');
        if (ids.size() != pickups.size()) throw runtime_error("mismatched feed positions");
        for (size_t i = 0; i < ids.size(); i++) context.offers.emplace_back(number(ids[i]), number(pickups[i]));
    }
    for (auto& [shift, context] : contexts) finish(context, prior + 86400, orders);
    cerr << "processed feed frames: " << frames << '\n';
}
