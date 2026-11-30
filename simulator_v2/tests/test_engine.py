import unittest
import math
from types import SimpleNamespace
from unittest.mock import patch

from engine import ExposureEngine,Fitted,MarketEngine,MetricsEngine,Simulation
from model import FeedReach,FeedSize
from refinement import RecencyPolicy

def fixture(close=100,complete=1,ride=10,win=1,rate=100):
    order=(123,0,'5','7',260,ride,2000,280,None,None)
    groups={'feed_exposure':1,'action':rate,'notice_state_rate':0,'win':win,'complete':complete,'notice_state_reaction':1,'notice_state_bid':1}
    lifetime=[[close,1.,1.]]
    data=dict(stats={k:{'*':[100,100*x]} for k,x in groups.items()},
        feed_reach={'pairs':{'5|5':[500,[500]]}},feed_size={'*':{'1':1}},feed_refresh={'search':[(15,1.)],'busy':[(13,1.)]},beta=[-.9,.2,-.3,0.],lookback=360,survival={'*':lifetime},
        samples={'pickup_m':{'5|5':[500]},'refresh':{'*':[15]},'premium':{'*':[1.]},'win_delay':{'feed':[1]},
        'pickup_s':{'1':[2]},'ride_factor':{'0':[1.]},'abort_block':{'*':[2]},
        'notice_state_wave':{'*':[1]},'notice_pick':{},'notice_state_reaction_delay':{},'notice_state_bid_delay':{},'notice_price_factor':{},'notice_markup':{}})
    index=SimpleNamespace(market={},zones={'5':[(500,'5')]},days={'5':[0]},by_zone={'5':[order]},active=lambda zone,t,r,lookback,alive: (
        [(order,500)] if zone=='5' and alive(order,t) else []))
    shift=dict(shift_start=0,shift_end=30)
    return order,index,Fitted(data),shift

class LifecycleTest(unittest.TestCase):
    def test_payment_only_on_completion(self):
        o,index,f,sh=fixture(ride=10)
        sim=Simulation(index,f,sh,(0,'5',1000),12,trace=True)
        result=sim.run()
        self.assertEqual((result['gross'],result['rides'],result['bids'],result['pickup']),(260,1,1,.5))
        self.assertIn('return_search',[r[1] for r in sim.events])
        self.assertEqual(sim.driver.zone,'7')
    def test_no_payment_on_abort(self):
        o,index,f,sh=fixture(complete=0)
        result=Simulation(index,f,sh,(0,'5',1000),12).run()
        self.assertEqual((result['bids'],result['abort'],result['gross']),(1,1,0))
    def test_no_payment_after_shift_end(self):
        o,index,f,sh=fixture(ride=100)
        result=Simulation(index,f,sh,(0,'5',1000),12).run()
        self.assertEqual((result['bids'],result['rides'],result['gross']),(1,0,0))
        self.assertGreater(result['drive'],0)
        self.assertLess(result['drive'],30)
    def test_market_close_removed_between_panels(self):
        o,index,f,sh=fixture(close=6,rate=0)
        sim=Simulation(index,f,sh,(0,'5',1000),12,trace=True)
        self.assertEqual(sim.run()['bids'],0)
        self.assertIn((6,'cancel',123),sim.events)
        self.assertFalse(sim.market.alive(o,6))

    def test_feed_attempt_due_at_refresh_runs_if_the_order_is_still_open(self):
        for close, expected in ((100, 1), (15, 0)):
            with self.subTest(close=close):
                _, index, fit, shift = fixture(close=close, rate=0)
                shift['shift_end'] = 16
                sim = Simulation(index, fit, shift, (0, '5', 1000), 12, trace=True,
                                 include_refresh_boundary=True)
                with patch.object(sim.behavior, 'bid_delay', return_value=15):
                    result = sim.run()
                self.assertEqual(result['feed_bids'], expected)
                self.assertEqual([t for t, k, *_ in sim.events if k == 'bid'],
                                 [15] if expected else [])

    def test_continuous_clock_sends_a_bid_before_a_subsecond_closure(self):
        _, index, fit, shift = fixture(close=1, rate=0)
        sim = Simulation(index, fit, shift, (0, '5', 1000), 12, trace=True,
                         continuous_feed_clock=True)
        with patch.object(sim.behavior, 'bid_delay', side_effect=lambda *a, round_seconds: (
                1 if round_seconds else 0.5)):
            result = sim.run()
        self.assertEqual(result['feed_bids'], 1)
        self.assertIn((0.5, 'bid', 123, 'feed'), sim.events)

    def test_recency_clock_uses_new_rate_after_a_time_bucket_boundary(self):
        fitted = SimpleNamespace(prob=lambda group, keys: 0.0 if keys[0] == 'recency|0' else 0.5)
        policy = RecencyPolicy(fitted, 'after_trip')
        policy.anchor = 0
        delay = policy.bid_delay('5', 0, 0, 3, -math.expm1(-1), round_seconds=False)
        self.assertAlmostEqual(delay, 7)
    def test_won_bid_not_closed_twice(self):
        o,index,f,sh=fixture(close=2)
        result=Simulation(index,f,sh,(0,'5',1000),12).run()
        self.assertEqual(result['gross'],260)
    def test_sampled_lifecycle_does_not_read_holdout_closure(self):
        o,index,f,sh=fixture()
        m=MarketEngine(index,f,17)
        poisoned=(*o[:8],-100,-100)
        self.assertEqual(m.closure(o),MarketEngine(index,f,17).closure(poisoned))
    def test_zero_activity_fee_not_charged_as_rejection(self):
        o,index,f,sh=fixture(rate=0)
        r=Simulation(index,f,sh,(0,'5',1000),12).run()
        self.assertGreater(r['frames'],0)
        self.assertEqual(r['bids'],0)
    def test_sticky_exposure_changes_selection_weight(self):
        order,index,fit,_=fixture()
        another=(124,*order[1:])
        index.by_zone['5'].append(another)
        index.days['5'].append(0)
        exposure=ExposureEngine(index,fit,MarketEngine(index,fit,12),12)
        with patch.object(fit,'prob',side_effect=lambda group,keys: float(keys[0]=='0')):
            first=set(exposure.show('5',1000,0))
            second=set(exposure.show('5',1000,15))
        self.assertEqual(len(first),1)
        self.assertEqual(len(second),1)
        self.assertTrue(first.isdisjoint(second))

    def test_empirical_feed_size_respects_live_candidate_count(self):
        order,index,fit,_=fixture()
        fit.feed_size=FeedSize({'*':{'15':1}})
        exposure=ExposureEngine(index,fit,MarketEngine(index,fit,12),12)
        self.assertEqual(set(exposure.show('5',1000,0)),{order[0]})
        self.assertEqual(exposure.show('5',1000,100),{})

    def test_feed_can_draw_an_empirical_empty_frame(self):
        order,index,fit,_=fixture()
        fit.feed_size=FeedSize({'*':{'0':1}})
        exposure=ExposureEngine(index,fit,MarketEngine(index,fit,12),12)
        self.assertEqual(exposure.show('5',1000,0),{})

    def test_trip_refreshes_destination_and_invalidates_old_refresh(self):
        _,index,fit,shift=fixture()
        sim=Simulation(index,fit,shift,(0,'5',1000),12,trace=True)
        with patch.object(sim.exposure,'show',wraps=sim.exposure.show) as show:
            sim.run()
        t=next(t for t,name,*_ in sim.events if name=='return_search')
        self.assertLess(t,15)
        self.assertEqual([call.args for call in show.call_args_list],
                         [('5',1000,0),('7',1000,t),('7',1000,t+15)])

    def test_trip_end_takes_priority_over_same_second_old_zone_refresh(self):
        _,index,fit,_=fixture(ride=11)
        shift=dict(shift_start=0,shift_end=31)
        sim=Simulation(index,fit,shift,(0,'5',1000),12)
        with patch.object(sim.exposure,'show',wraps=sim.exposure.show) as show:
            sim.run()
        self.assertEqual([call.args for call in show.call_args_list],
                         [('5',1000,0),('7',1000,15),('7',1000,30)])

    def test_trip_to_unmapped_zone_completes_with_empty_destination_feed(self):
        order,index,fit,shift=fixture()
        index.by_zone['5']=[(*order[:3],'other',*order[4:])]
        index.zones['other']=[]
        sim=Simulation(index,fit,shift,(0,'5',1000),12)
        self.assertEqual(sim.run()['gross'],260)
        self.assertEqual(sim.driver.zone,'other')
        self.assertEqual(sim.present,{})

    def test_training_pickups_allow_cross_zone_offer(self):
        order=(45,0,'7','5',200,10,1000,210,None,None)
        index=SimpleNamespace(market={},zones={'5':[(4000,'7')]},
                              days={'7':[0]},by_zone={'7':[order]})
        _,_,fit,_=fixture()
        fit.feed_reach=FeedReach({'pairs':{'5|7':[1000,[1000,4000]]}})
        exposure=ExposureEngine(index,fit,MarketEngine(index,fit,12),12)
        self.assertEqual(exposure.show('5',3000,0),{45:(order,1000)})
        self.assertEqual(exposure.show('5',500,0),{})

    def test_outside_radius_without_training_support_is_excluded(self):
        order=(45,0,'7','5',200,10,1000,210,None,None)
        index=SimpleNamespace(zones={'5':[(4000,'7')]},
                              days={'7':[0]},by_zone={'7':[order]})
        reach=FeedReach({'pairs':{}})
        self.assertEqual(list(reach.candidates(index,'5',0,3000,60,lambda o,t:True)),[])

    def test_matrix_fallback_does_not_inflate_pickup_to_radius(self):
        index=SimpleNamespace(zones={'5':[(1000,'7')]})
        reach=FeedReach({'pairs':{'5|7':[4000,[4000,5000]]}})
        _,pickups=reach.zones(index,'5',3000)[0]
        self.assertEqual(reach.pickup(pickups,.5),1000)

    def test_metrics_partial_deadhead(self):
        m=MetricsEngine(30)
        m.pickup(20,20,1000)
        self.assertEqual((m.result()['pickup'],m.result()['drive']),(.5,10))
    def test_empty_feed_wakes_when_a_candidate_arrives(self):
        order,index,fit,shift=fixture(rate=0)
        index.by_zone['5']=[(order[0],6,*order[2:])]
        index.days['5']=[6]
        sim=Simulation(index,fit,shift,(0,'5',1000),12,trace=True)
        sim.run()
        self.assertEqual([t for t,k,*_ in sim.events if k=='refresh'],[0,6,21])

    def test_won_smart_notice_starts_pickup_after_current_trip(self):
        order,index,fit,shift=fixture(rate=0)
        sim=Simulation(index,fit,shift,(0,'5',1000),12,trace=True)
        sim.set_phase('trip',0)
        sim.push(8,'done',((*order[:3],'5',*order[4:]),200))
        with patch.object(sim.trip,'durations',wraps=sim.trip.durations) as durations:
            sim.bid(1,order,500,'smartnotif')
            self.assertEqual(sim.driver.phase,'trip')
            r=sim.run()
        self.assertEqual((r['notice_bids'],r['advance_notice_bids'],r['rides'],r['gross']),(1,1,2,460))
        self.assertEqual(r['gap_n'],0)
        self.assertEqual(durations.call_count,1)
        self.assertIn((10,'trip'),sim.events)
        self.assertNotIn((3,'trip'),sim.events)

    def test_advance_auction_can_resolve_after_current_trip(self):
        order,index,fit,shift=fixture(rate=0)
        sim=Simulation(index,fit,shift,(0,'5',1000),12,trace=True)
        sim.set_phase('trip',0)
        sim.push(8,'done',((*order[:3],'5',*order[4:]),200))
        with patch.object(sim.auction,'send',return_value=(True,True,260,12)):
            sim.bid(1,order,500,'smartnotif')
            result=sim.run()
        self.assertIn((15,'trip'),sim.events)
        self.assertEqual((result['gross'],result['gap'],result['gap_n']),(460,5,1))

    def test_refresh_clock_uses_the_driver_state(self):
        _,_,fit,_=fixture()
        self.assertEqual(fit.refresh_delay('search',0,.4),15)
        self.assertEqual(fit.refresh_delay('busy',0,.4),13)

    def test_feed_bid_cannot_interrupt_trip(self):
        order,index,fit,shift=fixture(rate=0)
        sim=Simulation(index,fit,shift,(0,'5',1000),12)
        sim.set_phase('trip',0)
        sim.bid(1,order,500,'feed')
        self.assertEqual(sim.metrics.m['bids'],0)

    def test_phase_change_invalidates_scheduled_notice(self):
        _,index,fit,shift=fixture(rate=0)
        sim=Simulation(index,fit,shift,(0,'5',1000),12)
        sim.push(4,'notice',sim.notice_revision)
        sim.set_phase('pickup',1)
        self.assertEqual(sim.run()['notices'],0)

    def test_notice_accept_is_not_trip_completion(self):
        o,index,f,sh=fixture(complete=0,rate=0)
        sim=Simulation(index,f,sh,(0,'5',1000),12,trace=True)
        sim.push(0,'notice',sim.notice_revision)
        r=sim.run()
        self.assertEqual((r['notices'],r['notice_reactions'],r['notice_bids'],r['abort'],r['gross']),(1,1,1,1,0))

if __name__=='__main__':unittest.main()
