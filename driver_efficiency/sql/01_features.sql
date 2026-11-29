CREATE UNIQUE INDEX IF NOT EXISTS orders_key ON orders(order_id);
CREATE UNIQUE INDEX IF NOT EXISTS shifts_key ON shifts(shift_id);
CREATE INDEX IF NOT EXISTS bids_by_order ON bids(order_id);
CREATE INDEX IF NOT EXISTS bids_by_shift ON bids(shift_id,driver_id,bid_ts,order_id);
CREATE INDEX IF NOT EXISTS notices_by_key ON smart_notifications(shift_id,driver_id,order_id,sent_ts);
CREATE INDEX IF NOT EXISTS demand_lookup ON zone_demand(zone,slot_start);
CREATE INDEX IF NOT EXISTS shifts_driver ON shifts(driver_id,shift_start);

DROP TABLE IF EXISTS bid_features;
CREATE TABLE bid_features AS
SELECT b.rowid AS bid_id,b.*,s.shift_start,s.shift_end,o.created_ts,o.from_zone,o.to_zone,
       o.trip_distance_m,o.trip_duration_s,o.passenger_price,o.recommended_price,
       o.final_price, o.status AS order_status,
       b.bid_ts-o.created_ts AS age_s,
       b.bid_price-o.passenger_price AS premium,
       CASE WHEN o.passenger_price>0 THEN 1.0*b.bid_price/o.passenger_price-1 END AS premium_pct,
       CASE WHEN b.accept_ts>=b.bid_ts THEN 1 ELSE 0 END AS win,
       CASE WHEN b.outcome='done' AND b.done_ts>=b.accept_ts AND b.accept_ts>=b.bid_ts THEN 1 ELSE 0 END AS completed,
       CASE WHEN s.shift_id IS NOT NULL AND b.bid_ts BETWEEN s.shift_start AND s.shift_end THEN 1 ELSE 0 END AS in_shift,
       b.bid_ts/86400 AS day,(b.bid_ts/3600)%24 AS hour,
       (SELECT 1.0*d.orders/(1+d.drivers_in_feed) FROM zone_demand d
        WHERE d.zone=o.from_zone AND d.slot_start BETWEEN (b.bid_ts/900)*900-3600 AND (b.bid_ts/900)*900-900
        ORDER BY d.slot_start DESC LIMIT 1) AS pressure
FROM bids b LEFT JOIN shifts s ON s.shift_id=b.shift_id AND s.driver_id=b.driver_id
LEFT JOIN orders o ON o.order_id=b.order_id;
CREATE UNIQUE INDEX bidf_id ON bid_features(bid_id);
CREATE INDEX bidf_shift ON bid_features(shift_id,driver_id,bid_ts);
CREATE INDEX bidf_notice ON bid_features(shift_id,driver_id,order_id,source,bid_ts);
CREATE INDEX bidf_order ON bid_features(order_id);
CREATE INDEX bidf_day ON bid_features(day);
