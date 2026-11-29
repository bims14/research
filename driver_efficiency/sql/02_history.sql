DROP TABLE IF EXISTS completed_rides;
CREATE TABLE completed_rides AS
WITH valid AS (
 SELECT *,row_number() OVER(PARTITION BY shift_id,driver_id,order_id ORDER BY done_ts,bid_ts,bid_id) AS attempt
 FROM bid_features WHERE completed=1 AND in_shift=1 AND done_ts<=shift_end
), dedup AS (
 SELECT *, max(done_ts) OVER(PARTITION BY shift_id,driver_id ORDER BY accept_ts,done_ts,bid_id
  ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior_end
 FROM valid WHERE attempt=1
)
SELECT *,lead(accept_ts) OVER w AS next_accept,
       lead(pickup_m) OVER w AS next_pickup,
       sum(bid_price) OVER(PARTITION BY shift_id,driver_id ORDER BY done_ts,bid_id) AS revenue_so_far
FROM dedup
WINDOW w AS (PARTITION BY shift_id,driver_id ORDER BY accept_ts,done_ts,bid_id);
CREATE INDEX ride_by_shift ON completed_rides(shift_id,driver_id,done_ts);
CREATE INDEX ride_by_driver ON completed_rides(driver_id,done_ts);
CREATE INDEX ride_by_order ON completed_rides(order_id);

DROP TABLE IF EXISTS notice_features;
CREATE TABLE notice_features AS
WITH sequenced AS (
 SELECT n.rowid notice_id,n.*,s.shift_start,s.shift_end,
   lead(n.sent_ts) OVER (PARTITION BY n.shift_id,n.driver_id,n.order_id ORDER BY n.sent_ts,n.rowid) AS next_notice,
   count(*) OVER(PARTITION BY n.driver_id ORDER BY n.sent_ts RANGE BETWEEN 300 PRECEDING AND 1 PRECEDING) AS recent,
   row_number() OVER (PARTITION BY n.shift_id,n.driver_id,n.order_id ORDER BY n.sent_ts,n.rowid) AS repeat_index
 FROM smart_notifications n LEFT JOIN shifts s ON s.shift_id=n.shift_id AND s.driver_id=n.driver_id
), linked AS (
 SELECT q.*,(SELECT b.bid_id FROM bid_features b
   WHERE b.shift_id=q.shift_id AND b.driver_id=q.driver_id AND b.order_id=q.order_id AND b.source='smartnotif'
     AND b.bid_ts>=q.sent_ts AND b.bid_ts<=q.sent_ts+180 AND (q.next_notice IS NULL OR b.bid_ts<q.next_notice)
   ORDER BY b.bid_ts,b.bid_id LIMIT 1) AS linked_bid
 FROM sequenced q
)
SELECT n.*,b.win,b.completed AS linked_completed,b.bid_price AS linked_price,
       n.sent_ts/86400 AS day,(n.sent_ts/3600)%24 AS hour,
       CASE WHEN n.status IN ('accept','decline','acceptFailed') THEN 1 ELSE 0 END AS engaged,
       CASE WHEN n.status='accept' THEN 1 ELSE 0 END AS accepted,
       n.reaction_ts-n.sent_ts AS response_s,
       (SELECT 1.0*d.orders/(1+d.drivers_in_feed) FROM zone_demand d
        WHERE d.zone=n.driver_zone AND d.slot_start BETWEEN (n.sent_ts/900)*900-3600 AND (n.sent_ts/900)*900-900
        ORDER BY d.slot_start DESC LIMIT 1) AS pressure
FROM linked n LEFT JOIN bid_features b ON b.bid_id=n.linked_bid;
CREATE INDEX noticef_shift ON notice_features(shift_id);
CREATE INDEX noticef_day ON notice_features(day);

DROP TABLE IF EXISTS core_shift;
CREATE TABLE core_shift AS
WITH bid_a AS (
 SELECT shift_id,count(*) AS bids,sum(win) AS wins,
 sum(CASE WHEN win=0 THEN 1 ELSE 0 END) AS failed_bids,
 sum(CASE WHEN win=1 AND completed=0 THEN 1 ELSE 0 END) AS wins_incomplete
 FROM bid_features WHERE in_shift=1 GROUP BY shift_id
), ride_a AS (
 SELECT shift_id,count(*) AS completed_rides,sum(bid_price) AS gross,
 sum(CASE WHEN trip_distance_m>=0 THEN trip_distance_m END)/1000.0 AS trip_km,
 sum(CASE WHEN pickup_m>=0 THEN pickup_m END)/1000.0 AS pickup_km,
 sum(CASE WHEN pickup_s BETWEEN 0 AND done_ts-accept_ts THEN pickup_s END) AS pickup_s,
 sum(CASE WHEN pickup_s BETWEEN 0 AND done_ts-accept_ts THEN done_ts-accept_ts-pickup_s END) AS passenger_s,
 sum(CASE WHEN prior_end IS NOT NULL AND accept_ts<prior_end THEN 1 ELSE 0 END) AS overlaps,
 sum(max(0,done_ts-max(accept_ts,coalesce(prior_end,accept_ts)))) AS occupied_s_union,
 avg(CASE WHEN next_accept>=done_ts THEN next_accept-done_ts END) AS between_ride_s,
 min(accept_ts) AS first_win,max(done_ts) AS last_completion,
 min(CASE WHEN revenue_so_far>=350 THEN done_ts END) AS target_350_ts,
 min(CASE WHEN revenue_so_far>=500 THEN done_ts END) AS target_500_ts,
 min(CASE WHEN revenue_so_far>=1000 THEN done_ts END) AS target_1000_ts
 FROM completed_rides GROUP BY shift_id
), note_a AS (
 SELECT shift_id,count(*) AS notifications,sum(engaged) AS reactions,sum(accepted) AS notice_accepts,
 sum(linked_bid IS NOT NULL) AS noticed_bids,sum(coalesce(linked_completed,0)) AS notice_completions,
 sum(CASE WHEN linked_completed=1 THEN linked_price ELSE 0 END) AS notice_completion_revenue
 FROM notice_features WHERE sent_ts BETWEEN shift_start AND shift_end GROUP BY shift_id
)
SELECT s.*,(s.shift_end-s.shift_start)/3600.0 AS hours,
  coalesce(r.gross,0) AS gross, coalesce(r.completed_rides,0) AS completed_rides,
  3600.0*coalesce(r.gross,0)/nullif(s.shift_end-s.shift_start,0) AS gross_hour,
  3600.0*r.gross/nullif(r.passenger_s,0) AS gross_passenger_hour,
  1.0*r.gross/nullif(coalesce(r.pickup_km,0)+coalesce(r.trip_km,0),0) AS gross_km,
  coalesce(b.bids,0) AS bids,coalesce(b.wins,0) AS wins,coalesce(b.failed_bids,0) AS failed_bids,
  coalesce(b.wins_incomplete,0) AS wins_incomplete,
  1.0*b.bids/nullif(r.completed_rides,0) AS bids_per_ride,
  1.0*b.wins/nullif(b.bids,0) AS win_rate,
  coalesce(r.trip_km,0) AS trip_km,coalesce(r.pickup_km,0) AS pickup_km,
  coalesce(r.pickup_s,0) AS pickup_s,coalesce(r.passenger_s,0) AS passenger_s,
  coalesce(r.occupied_s_union,0) AS occupied_s_union,
  s.shift_end-s.shift_start-coalesce(r.occupied_s_union,0) AS unclassified_s,
  coalesce(r.overlaps,0) AS trip_overlap_count,r.between_ride_s,r.first_win,r.last_completion,
  r.target_350_ts-s.shift_start AS seconds_to_350,
  r.target_500_ts-s.shift_start AS seconds_to_500,
  r.target_1000_ts-s.shift_start AS seconds_to_1000,
  coalesce(n.notifications,0) AS notifications,coalesce(n.reactions,0) AS reactions,
  coalesce(n.notice_accepts,0) AS notice_accepts,coalesce(n.noticed_bids,0) AS noticed_bids,
  coalesce(n.notice_completions,0) AS notice_completions,coalesce(n.notice_completion_revenue,0) AS notice_completion_revenue,
  s.shift_start/86400 AS day,(s.shift_start/3600)%24 AS hour
FROM shifts s LEFT JOIN ride_a r USING(shift_id) LEFT JOIN bid_a b USING(shift_id) LEFT JOIN note_a n USING(shift_id);
CREATE UNIQUE INDEX core_shift_id ON core_shift(shift_id);

DROP TABLE IF EXISTS ride_choice;
CREATE TABLE ride_choice AS
WITH sequenced AS (
 SELECT *,lead(done_ts) OVER w AS second_done,lead(bid_price) OVER w AS second_price,
   max(done_ts) OVER(PARTITION BY driver_id ORDER BY accept_ts, done_ts,bid_id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior_driver_end
 FROM completed_rides
 WINDOW w AS (PARTITION BY shift_id,driver_id ORDER BY accept_ts,done_ts,bid_id)
)
SELECT *,
   (accept_ts-created_ts) AS passenger_wait_to_win,
   3600.0*bid_price/nullif(done_ts-accept_ts,0) AS cycle_gross_hour,
   CASE WHEN next_accept>=done_ts THEN 3600.0*bid_price/nullif(next_accept-accept_ts,0) END AS postwait_gross_hour,
   1000.0*bid_price/nullif(pickup_m+trip_distance_m,0) AS gross_km,
   CASE WHEN shift_end-done_ts>=900 THEN 1 ELSE 0 END AS follow_15,
   CASE WHEN shift_end-done_ts>=1800 THEN 1 ELSE 0 END AS follow_30,
   CASE WHEN shift_end-done_ts>=3600 THEN 1 ELSE 0 END AS follow_60,
   CASE WHEN shift_end-done_ts>=900 THEN coalesce((SELECT sum(q.bid_price) FROM completed_rides q WHERE q.shift_id=sequenced.shift_id AND q.driver_id=sequenced.driver_id AND q.done_ts>sequenced.done_ts AND q.done_ts<=sequenced.done_ts+900),0) END AS future_15,
   CASE WHEN shift_end-done_ts>=1800 THEN coalesce((SELECT sum(q.bid_price) FROM completed_rides q WHERE q.shift_id=sequenced.shift_id AND q.driver_id=sequenced.driver_id AND q.done_ts>sequenced.done_ts AND q.done_ts<=sequenced.done_ts+1800),0) END AS future_30,
   CASE WHEN shift_end-done_ts>=3600 THEN coalesce((SELECT sum(q.bid_price) FROM completed_rides q WHERE q.shift_id=sequenced.shift_id AND q.driver_id=sequenced.driver_id AND q.done_ts>sequenced.done_ts AND q.done_ts<=sequenced.done_ts+3600),0) END AS future_60
FROM sequenced;
CREATE INDEX ridechoice_to ON ride_choice(to_zone,day);
