DROP TABLE IF EXISTS shift_metrics;
CREATE TABLE shift_metrics AS
SELECT s.*,f.snapshots AS feed_snapshots,f.offers AS visible_order_slots,
 f.unique_orders AS unique_visible_orders,1.0*f.offers/nullif(f.snapshots,0) AS mean_feed_size,
 f.first_feed,f.last_feed,f.first_zone,f.radius_m,
 s.gross-6*(s.trip_km+s.pickup_km)-40*s.hours AS margin_low_cost,
 .95*s.gross-10*(s.trip_km+s.pickup_km)-70*s.hours AS margin_base_cost,
 .90*s.gross-16*(s.trip_km+s.pickup_km)-120*s.hours AS margin_high_cost
FROM core_shift s LEFT JOIN feed_shift f USING(shift_id,driver_id);
CREATE UNIQUE INDEX shift_metrics_id ON shift_metrics(shift_id);

DROP TABLE IF EXISTS zone_metrics;
CREATE TABLE zone_metrics AS
WITH demand AS (
 SELECT zone,slot_start/86400 day,(slot_start/3600)%24 hour,count(*) AS slots,
  sum(orders) AS market_orders,sum(rides) AS market_rides,sum(cancelled_no_driver) AS no_driver,
  avg(drivers_in_feed) AS drivers_in_feed,avg(drivers_with_bids) AS drivers_with_bids,
  sum(avg_passenger_price*orders)/nullif(sum(orders),0) AS mean_passenger_price
 FROM zone_demand GROUP BY 1,2,3
), bids AS (
 SELECT from_zone zone,day,hour,count(*) AS bids,sum(win) AS wins,sum(completed) AS completions,
  avg(CASE WHEN completed=1 THEN bid_price END) AS mean_completed_bid
 FROM bid_features WHERE in_shift=1 GROUP BY 1,2,3
), terminal AS (
 SELECT to_zone zone, done_ts/86400 day, (done_ts/3600)%24 hour,count(*) AS arrivals,
  avg(future_15) AS next_15_gross,avg(future_30) AS next_30_gross,avg(future_60) AS next_60_gross,
  count(future_15) AS n15,count(future_30) AS n30,count(future_60) AS n60,
  avg(CASE WHEN next_accept>=done_ts THEN next_accept-done_ts END) AS next_win_s_observed,
  avg(CASE WHEN next_accept>=done_ts THEN next_pickup END)/1000.0 AS next_pickup_km_observed
 FROM ride_choice GROUP BY 1,2,3
), keys AS (
 SELECT zone,day,hour FROM demand UNION SELECT zone,day,hour FROM bids UNION SELECT zone,day,hour FROM terminal
)
SELECT k.*,d.slots,d.market_orders,d.market_rides,d.no_driver,d.drivers_in_feed,d.drivers_with_bids,d.mean_passenger_price,
 1.0*d.market_orders/nullif(d.slots*d.drivers_in_feed,0) AS orders_per_driver_per_slot,
 b.bids,b.wins,b.completions,1.0*b.wins/nullif(b.bids,0) AS win_rate,b.mean_completed_bid,
 t.arrivals,t.next_15_gross,t.next_30_gross,t.next_60_gross,t.n15,t.n30,t.n60,t.next_win_s_observed,t.next_pickup_km_observed
FROM keys k LEFT JOIN demand d USING(zone,day,hour)
LEFT JOIN bids b USING(zone,day,hour) LEFT JOIN terminal t USING(zone,day,hour);

DROP TABLE IF EXISTS driver_metrics;
CREATE TABLE driver_metrics AS
WITH grouped AS (
 SELECT driver_id,count(*) AS shifts,count(DISTINCT day) AS active_dates,
   sum(hours) AS hours,sum(gross) AS gross,sum(completed_rides) AS completed_rides,
   sum(bids) AS bids,sum(wins) AS wins,sum(failed_bids) AS failed_bids,
   sum(pickup_km) AS pickup_km,sum(trip_km) AS trip_km,sum(pickup_s) AS pickup_s,
   sum(passenger_s) AS passenger_s,sum(unclassified_s) AS unclassified_s,
   sum(notifications) AS notifications,sum(reactions) AS reactions,sum(notice_completions) AS notice_completions,
   sum(feed_snapshots) AS feed_snapshots,sum(unique_visible_orders) AS sum_shift_unique_visible_orders,
   sum(visible_order_slots)*1.0/nullif(sum(feed_snapshots),0) AS mean_feed_size,
   avg(gross_hour) AS mean_shift_gross_hour,
   avg(gross_hour*gross_hour)-avg(gross_hour)*avg(gross_hour) AS var_shift_gross_hour,
   avg(seconds_to_500)/60.0 AS mean_minutes_to_500_when_reached,
   1.0*sum(seconds_to_500 IS NOT NULL)/count(*) AS share_reaching_500,
   sum(margin_low_cost) AS margin_low_cost,sum(margin_base_cost) AS margin_base_cost,sum(margin_high_cost) AS margin_high_cost
 FROM shift_metrics GROUP BY driver_id
), strategy AS (
 SELECT driver_id,
   avg(CASE WHEN source='feed' THEN 1.0 ELSE 0.0 END) AS feed_bid_share,
   avg(CASE WHEN premium>0 THEN 1.0 ELSE 0.0 END) AS above_ask_share,
   avg(CASE WHEN premium=0 THEN 1.0 ELSE 0.0 END) AS equal_ask_share,
   avg(CASE WHEN pickup_m>=0 THEN pickup_m END)/1000.0 AS avg_bid_pickup_km,
   avg(passenger_price) AS avg_requested_price,avg(trip_duration_s)/60.0 AS avg_requested_minutes,
   avg(CASE WHEN age_s>=0 THEN age_s END) AS avg_bid_age_s
 FROM bid_features WHERE in_shift=1 GROUP BY driver_id
)
SELECT g.*,1.0*g.gross/nullif(g.hours,0) AS gross_hour,
 1.0*g.gross/nullif(g.trip_km+g.pickup_km,0) AS gross_km,
 1.0*g.gross/nullif(g.bids,0) AS gross_bid,
 1.0*g.gross/nullif(g.notifications,0) AS gross_notice,
 1.0*g.completed_rides/nullif(g.hours,0) AS rides_hour,
 1.0*g.bids/nullif(g.completed_rides,0) AS bids_per_ride,
 1.0*g.wins/nullif(g.bids,0) AS win_rate,
 1000.0*g.pickup_km/nullif(g.gross,0) AS pickup_km_per_1000,
 s.feed_bid_share,s.above_ask_share,s.equal_ask_share,s.avg_bid_pickup_km,s.avg_requested_price,s.avg_requested_minutes,s.avg_bid_age_s
FROM grouped g LEFT JOIN strategy s USING(driver_id);
