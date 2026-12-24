"""Offline contracts for exact new-order delayed cancellation."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import unittest

from booking import Slot, Cancelled
from booking_test_mode import BookingTestMode, parse_test_minutes


class TestModeTests(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.now = 1000
        self.engine = BookingTestMode(lambda key: deepcopy(self.store.get(key, {})),
            lambda key, value: self.store.update({key: deepcopy(value)}), lambda: self.now)
        self.slot = Slot('2099-01-01','18:00-19:00',1,'88','23','1号场地','4','周四',0,
                         _confirmed=True,stadium_id='9',venue_id='8',venue='风雨球馆',
                         category_id='3',confirmed_id='12')
        self.raw = dict(order_id='12',order_num='official',stadium_id='9',venue_id='8',stadium_name='风雨球馆',audit_status=1)
        self.detail = dict(details_id='13',date=self.slot.date,interval_time=self.slot.time,
                           area_id='23',area_name='1号场地',price='0.00',status=1)
        self.data = dict(order_id='12',order_num='official',price='免费',audit_status=1,details=[self.detail])
        self.client = SimpleNamespace(account='owner',_lock=threading.RLock(),api=Mock())
        self.api = self.client.api
        self.api.client.base_url = 'https://offline.invalid'
        self.rows = [self.raw]
        self.api.my_subscribe.side_effect = lambda page: dict(status=1,data=deepcopy(self.rows) if page==1 else [])
        self.api.order_details.side_effect = lambda *args: dict(status=1,data=deepcopy(self.data))
        def post(*args, **kw):
            self.data.update(audit_status=3,details=[])
            return Mock(json=lambda:dict(status=1))
        self.api.client.post.side_effect = post

    def test_each_success_has_its_own_deadline_and_default_is_one_minute(self):
        self.engine.register(self.client, self.slot, 8)
        self.now += 10
        self.engine.register(self.client, replace(self.slot, confirmed_id="77"))
        self.assertEqual(self.engine.snapshot("owner")["due_at"], 1070)
        self.assertEqual(self.engine.snapshot("owner")["pending"], 2)
        self.assertEqual(self.engine.snapshot("other")["pending"], 0)

    def test_zero_minutes_cancels_immediately_after_identification(self):
        self.engine.register(self.client, self.slot, 0)
        self.assertTrue(self.engine.next_action('owner'))
        state = self.engine.process_due(self.client)
        self.assertEqual((state['pending'], state['completed']), (0, 1))
        self.api.client.post.assert_called_once()
        self.assertEqual(self.api.client.post.call_args.kwargs['data']['order_id'], '12')

    def test_waits_full_delay_and_cancels_exact_order_once(self):
        self.engine.register(self.client,self.slot,3)
        self.engine.process_due(self.client)
        self.api.client.post.assert_not_called()
        self.now=1179.9
        self.assertFalse(self.engine.next_action('owner'))
        self.engine.process_due(self.client)
        self.api.client.post.assert_not_called()
        self.now=1180
        state=self.engine.process_due(self.client)
        self.assertEqual((state['pending'],state['completed']),(0,1))
        self.api.client.post.assert_called_once()
        self.assertEqual(self.api.client.post.call_args.kwargs['data']['order_id'],'12')
        self.engine.process_due(self.client)
        self.api.client.post.assert_called_once()

    def test_restart_recovers_pending_but_other_account_cannot_act(self):
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        self.now=1060
        restarted=BookingTestMode(lambda k:deepcopy(self.store.get(k,{})),lambda k,v:None,lambda:self.now)
        self.client.account='other'
        self.assertIsNone(restarted.process_due(self.client))
        self.api.client.post.assert_not_called()
        self.client.account='owner'
        self.assertEqual(restarted.process_due(self.client)['completed'],1)

    def test_unknown_cancel_result_never_reposts_even_after_restart(self):
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        self.now=1060
        self.api.client.post.side_effect=TimeoutError()
        self.assertTrue(self.engine.process_due(self.client)['needs_attention'])
        self.now=1100
        restarted=BookingTestMode(lambda k:deepcopy(self.store.get(k,{})),lambda k,v:None,lambda:self.now)
        restarted.process_due(self.client)
        self.api.client.post.assert_called_once()
        self.data.update(audit_status=3,details=[])
        self.now=1140
        self.assertEqual(restarted.process_due(self.client)['completed'],1)
        self.api.client.post.assert_called_once()

    def test_mismatched_paid_or_multiple_details_never_cancel(self):
        for changed in [dict(area_id='24'),dict(date='2099-01-02'),dict(price='1')]:
            with self.subTest(changed=changed):
                self.detail.update(area_id='23',date=self.slot.date,price='0')
                self.detail.update(changed)
                engine=BookingTestMode(lambda k:{},lambda k,v:None,lambda:self.now)
                engine.register(self.client,self.slot,1)
                self.now+=60
                engine.process_due(self.client)
                self.api.client.post.assert_not_called()
        self.detail.update(area_id='23',date=self.slot.date,price='0')
        self.data['details']=[self.detail,self.detail]
        self.engine.register(self.client,self.slot,1)
        self.now+=60
        self.engine.process_due(self.client)
        self.api.client.post.assert_not_called()

    def test_no_id_binds_only_new_unique_exact_match(self):
        self.rows=[]
        no_id=replace(self.slot,confirmed_id='')
        token=self.engine.prepare(self.client,no_id,2)
        self.engine.register(self.client,no_id,2,token=token)
        self.rows=[self.raw]
        self.engine.process_due(self.client)
        self.assertEqual(self.engine._rows('owner')[0]['order_id'],'12')
        self.now=1120
        self.assertEqual(self.engine.process_due(self.client)['completed'],1)

    def test_old_or_ambiguous_order_is_never_bound(self):
        no_id=replace(self.slot,confirmed_id='')
        token=self.engine.prepare(self.client,no_id)
        self.engine.register(self.client,no_id,token=token)
        self.now=1300
        self.engine.process_due(self.client)
        self.assertIsNone(self.engine._rows('owner')[0]['target'])
        self.api.client.post.assert_not_called()
        other=BookingTestMode(lambda k:{},lambda k,v:None,lambda:self.now)
        self.rows=[]
        token=other.prepare(self.client,no_id)
        self.rows=[self.raw,dict(self.raw,order_id='14')]
        self.api.order_details.side_effect=lambda oid,*args:dict(status=1,data={**deepcopy(self.data),'order_id':oid})
        other.register(self.client,no_id,token=token)
        other.process_due(self.client)
        self.assertIsNone(other._rows('owner')[0]['target'])
        self.api.client.post.assert_not_called()

    def test_failed_durable_submit_write_blocks_cancellation(self):
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        self.engine.save=Mock(side_effect=OSError())
        self.now=1060
        with self.assertRaises(OSError):self.engine.process_due(self.client)
        self.api.client.post.assert_not_called()

    def test_input_validation_and_unconfirmed_success(self):
        for v in (True,-1,1.5,'nan',1441,None):
            with self.assertRaises(ValueError):parse_test_minutes(v)
        self.assertEqual(parse_test_minutes(0),0)
        self.assertEqual(parse_test_minutes('0'),0)
        self.assertEqual(parse_test_minutes('3'),3)
        with self.assertRaises(ValueError):self.engine.register(self.client,replace(self.slot,_confirmed=False))
        self.engine.register(self.client,replace(self.slot,confirmed_id=''))
        self.assertTrue(self.engine.snapshot('owner')['needs_attention'])
        self.assertFalse(self.engine.next_action('owner'))

    def test_manual_cancel_resolves_timer_without_post_and_absent_area_id_is_supported(self):
        self.detail.pop('area_id')
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        self.data.update(audit_status=3,details=[])
        self.now=1060
        self.assertEqual(self.engine.process_due(self.client)['completed'],1)
        self.api.client.post.assert_not_called()

    def test_binding_expires_and_does_not_block_normal_booking_forever(self):
        self.rows=[]
        slot=replace(self.slot,confirmed_id='')
        token=self.engine.prepare(self.client,slot)
        self.engine.register(self.client,slot,token=token)
        self.now=1301
        self.rows=[self.raw]
        self.engine.process_due(self.client)
        self.assertTrue(self.engine.snapshot('owner')['needs_attention'])
        self.assertFalse(self.engine.has_pending('owner'))
        self.api.order_details.assert_not_called()
        self.api.client.post.assert_not_called()

    def test_failed_registration_is_not_left_armed_and_duplicate_token_is_ignored(self):
        self.engine.save=Mock(side_effect=OSError())
        with self.assertRaises(OSError):self.engine.register(self.client,self.slot)
        self.assertFalse(self.engine.has_pending('owner'))
        self.engine.save=lambda k,v:None
        self.rows=[]
        slot=replace(self.slot,confirmed_id='')
        token=self.engine.prepare(self.client,slot)
        self.assertTrue(self.engine.register(self.client,slot,token=token))
        self.assertFalse(self.engine.register(self.client,slot,token=token))

    def test_prepare_stop_between_pages_prevents_additional_requests(self):
        stopped = threading.Event()
        def read(page):
            stopped.set()
            return dict(status=1,data=[self.raw])
        self.api.my_subscribe.side_effect=read
        with self.assertRaises(Cancelled):
            self.engine.prepare(self.client,self.slot,cancel_event=stopped)
        self.api.my_subscribe.assert_called_once_with(page=1)
        self.assertFalse(self.engine.has_pending('owner'))
        self.api.my_subscribe.reset_mock()
        with self.assertRaises(Cancelled):
            self.engine.prepare(self.client,self.slot,cancel_event=stopped)
        self.api.my_subscribe.assert_not_called()

    def test_stopping_new_prepare_does_not_disable_registered_cancellation(self):
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        stopped = threading.Event()
        stopped.set()
        with self.assertRaises(Cancelled):
            self.engine.prepare(self.client,self.slot,cancel_event=stopped)
        self.now=1060
        self.assertEqual(self.engine.process_due(self.client)['completed'],1)
        self.api.client.post.assert_called_once()


    def test_countdown_error_phase_and_new_round_status_are_current(self):
        self.engine.register(self.client,self.slot,1)
        self.engine.process_due(self.client)
        status=self.engine.snapshot('owner')['status']
        self.assertIn('剩余 60 秒',status)
        self.assertIn('北京时间',status)
        self.engine.phase('owner','正在核对本地防重')
        self.assertEqual(self.engine.snapshot('owner')['status'],'正在核对本地防重')
        self.engine.phase('owner','')
        self.now=1060
        self.api.order_details.side_effect=TimeoutError()
        self.engine.process_due(self.client)
        self.assertIn('暂时无法读取',self.engine.snapshot('owner')['status'])
        self.assertNotIn('剩余 0',self.engine.snapshot('owner')['status'])

if __name__=='__main__':unittest.main()
