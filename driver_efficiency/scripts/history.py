"""Build event-level outcomes and compute cross-file consistency audit."""
import sys
from common import db, sql, WORK, write_json

c=db()
if '--audit-only' not in sys.argv:
    sql(c,'02_history.sql')
queries = {
 'drivers':'SELECT count(DISTINCT driver_id) FROM shifts',
 'shift_invalid_duration':'SELECT count(*) FROM shifts WHERE shift_end<=shift_start',
 'zero_reported_rides':'SELECT count(*) FROM shifts WHERE rides=0',
 'id_orders':'SELECT count(DISTINCT order_id) FROM orders',
 'distinct_bid_order_driver_shift':'SELECT count(*) FROM (SELECT 1 FROM bids GROUP BY order_id,driver_id,shift_id)',
 'shift_overlap':'SELECT count(*) FROM (SELECT shift_start,max(shift_end) OVER(PARTITION BY driver_id ORDER BY shift_start,shift_end,shift_id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) p FROM shifts) WHERE shift_start<p',
 'missing_order_bid':'SELECT count(*) FROM bid_features WHERE created_ts IS NULL',
 'missing_shift_bid':'SELECT count(*) FROM bid_features WHERE shift_start IS NULL',
 'outside_shift_bid':'SELECT count(*) FROM bid_features WHERE shift_start IS NOT NULL AND in_shift=0',
 'bid_before_order':'SELECT count(*) FROM bid_features WHERE age_s<0',
 'accept_before_bid':'SELECT count(*) FROM bid_features WHERE accept_ts<bid_ts',
 'done_before_accept':'SELECT count(*) FROM bid_features WHERE done_ts<accept_ts',
 'any_bid_orders':'SELECT count(DISTINCT order_id) FROM bid_features WHERE created_ts IS NOT NULL',
 'any_win_orders':'SELECT count(DISTINCT order_id) FROM bid_features WHERE created_ts IS NOT NULL AND win=1',
 'any_completed_orders':'SELECT count(DISTINCT order_id) FROM bid_features WHERE created_ts IS NOT NULL AND completed=1',
 'multiple_completed_order':'SELECT count(*) FROM (SELECT order_id FROM bid_features WHERE completed=1 GROUP BY order_id HAVING count(*)>1)',
 'multiple_driver_completed_order':'SELECT count(*) FROM (SELECT order_id FROM bid_features WHERE completed=1 GROUP BY order_id HAVING count(DISTINCT driver_id)>1)',
 'repeated_completed_attempts':'SELECT coalesce(sum(n-1),0) FROM (SELECT count(*) n FROM bid_features WHERE completed=1 GROUP BY order_id,driver_id,shift_id HAVING n>1)',
 'completed_outside_end':'SELECT count(*) FROM bid_features WHERE completed=1 AND in_shift=1 AND done_ts>shift_end',
 'outcome_done_invalid':'SELECT count(*) FROM bid_features WHERE outcome="done" AND completed=0',
 'zero_observed_rides':'SELECT count(*) FROM core_shift WHERE completed_rides=0',
 'rides_match':'SELECT count(*) FROM core_shift WHERE rides=completed_rides',
 'earnings_match':'SELECT count(*) FROM core_shift WHERE earnings=gross',
 'observed_total_gross':'SELECT sum(gross) FROM core_shift',
 'reported_total_earnings':'SELECT sum(earnings) FROM core_shift',
 'observed_total_rides':'SELECT sum(completed_rides) FROM core_shift',
 'reported_total_rides':'SELECT sum(rides) FROM core_shift',
 'trip_overlaps_within_shift':'SELECT sum(trip_overlap_count) FROM core_shift',
 'trip_overlaps_across_driver':'SELECT count(*) FROM ride_choice WHERE accept_ts<prior_driver_end',
 'pickup_time_above_occupied':'SELECT count(*) FROM completed_rides WHERE pickup_s>done_ts-accept_ts',
 'nonpositive_order_price':'SELECT count(*) FROM orders WHERE passenger_price<=0',
 'nonpositive_bid_price':'SELECT count(*) FROM bids WHERE bid_price<=0',
 'nonpositive_order_distance':'SELECT count(*) FROM orders WHERE trip_distance_m<=0',
 'nonpositive_order_duration':'SELECT count(*) FROM orders WHERE trip_duration_s<=0',
 'negative_pickup_bid':'SELECT count(*) FROM bids WHERE pickup_s<0 OR pickup_m<0',
 'cancel_before_order':'SELECT count(*) FROM orders WHERE cancel_ts<created_ts',
 'missing_order_notice':'SELECT count(*) FROM smart_notifications n LEFT JOIN orders o USING(order_id) WHERE o.order_id IS NULL',
 'missing_shift_notice':'SELECT count(*) FROM notice_features WHERE shift_start IS NULL',
 'notice_outside_shift':'SELECT count(*) FROM notice_features WHERE shift_start IS NOT NULL AND sent_ts NOT BETWEEN shift_start AND shift_end',
 'notice_reaction_before_sent':'SELECT count(*) FROM notice_features WHERE response_s<0',
 'notice_accept_unlinked_completion':'SELECT count(*) FROM notice_features WHERE status="accept" AND coalesce(linked_completed,0)=0',
 'notice_accept_no_completed_same_key':'SELECT count(*) FROM notice_features n WHERE status="accept" AND NOT EXISTS (SELECT 1 FROM bid_features b WHERE b.order_id=n.order_id AND b.driver_id=n.driver_id AND b.shift_id=n.shift_id AND b.completed=1 AND b.bid_ts>=n.sent_ts)',
 'notice_no_reaction_time':'SELECT count(*) FROM notice_features WHERE reaction_ts IS NULL',
 'notice_repeated_pair':'SELECT count(*) FROM notice_features WHERE repeat_index>1',
 'notice_linked_bid':'SELECT count(*) FROM notice_features WHERE linked_bid IS NOT NULL',
 'notice_linked_completed':'SELECT count(*) FROM notice_features WHERE linked_completed=1',
 'notice_linked_revenue':'SELECT sum(linked_price) FROM notice_features WHERE linked_completed=1',
 'notice_unique_linked_bid':'SELECT count(DISTINCT linked_bid) FROM notice_features',
 'unmapped_order_from':'SELECT count(*) FROM orders WHERE from_zone NOT IN (SELECT zone_a FROM zone_distances WHERE zone_a=zone_b)',
 'unmapped_order_to':'SELECT count(*) FROM orders WHERE to_zone NOT IN (SELECT zone_a FROM zone_distances WHERE zone_a=zone_b)'
}
audit={}
for name, q in queries.items():
    audit[name]=c.execute(q).fetchone()[0]
print('audit',audit,flush=True)
write_json('relationships.json',audit,WORK)
