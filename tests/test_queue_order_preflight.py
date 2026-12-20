"""Cross-sport preflight and one-use authenticated first-page evidence, offline only."""
import queue
import tempfile
import unittest
from copy import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from booking import Booking, SafeError
from desktop_features import DesktopFeatures
from identity import IdentityManager
from orders import fetch_orders, OrdersError
from test_identity import Memory
from test_orders import raw, api_for


class QueueOrderPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.b = Booking('fixture-sid', 'fixture-uid', multi=True,
                         state_path=Path(self.tmp.name)/'orders.db')
        self.store = Memory({'sid':'fixture-sid', 'uid':'fixture-uid'})
        self.features = DesktopFeatures.__new__(DesktopFeatures)
        self.features.app = SimpleNamespace(client=self.b, recent_order_limit=5,
                                            storage_load=self.store.load, storage_save=self.store.save)
        self.features._reminder_session = None
        self.features.reconciliations = queue.Queue()
        self.courts = [dict(self.b.court), dict(self.b.court, stadium_id='13',venue_id='11',category_id='3')]
        self.rows = [raw('cancel', 4, audit_status_text='未核销', stadium_name='羽毛球')]
        self.rows[0].update(stadium_id='13',venue_id='11',area_id='23')
        with self.b._db() as db:
            db.execute('INSERT OR REPLACE INTO sport_venues VALUES (?,?,?)',('13','11','3'))
            db.execute('INSERT INTO order_slots VALUES (?,?,?,?,?,?,?,?)',
                       (self.b.account,'2026-12-18','13','11','19:30-21:00','23','success','cancel'))

    def install(self, state=3):
        self.b.api = api_for([self.rows, []])
        self.b.api._uid = 'fixture-uid'
        self.b.api.client = self.b.client
        self.b.api.order_details.return_value = {'status':1,'data':{'details':[{'status':state}]}}

    def validate(self, client=None):
        return self.features.validate_client(client or self.b,target_days=('2026-12-18',),queue_courts=self.courts)

    def test_cross_sport_cancel_releases_only_target_with_one_list_scan(self):
        self.install()
        self.validate()
        self.assertEqual([c.kwargs['page'] for c in self.b.api.my_subscribe.call_args_list],[1,2])
        self.b.api.order_details.assert_called_once_with('cancel','')
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM order_slots').fetchone()[0],0)

    def test_unknown_detail_keeps_lock_and_updates_owner_from_copy(self):
        self.install(4)
        clone = copy(self.b)
        self.validate(clone)
        self.assertEqual(self.b._monitor_order_states,clone._monitor_order_states)
        self.assertIn('unknown',next(iter(self.b._monitor_order_states.values())))
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM order_slots').fetchone()[0],1)

    def test_repeated_page_cannot_unlock(self):
        self.install()
        self.b.api.my_subscribe.side_effect = [{'status':1,'data':self.rows}]*2
        with self.assertRaises(Exception):self.validate()
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM order_slots').fetchone()[0],1)

    def test_first_page_is_one_use_and_generation_bound(self):
        self.install()
        self.b.client.session_generation = 1
        manager = IdentityManager(self.store)
        self.assertEqual(manager.validate(self.b).state,'valid')
        evidence = manager.take_first_page(self.b)
        self.assertIsNotNone(evidence)
        self.assertIsNone(manager.take_first_page(self.b))
        self.b.client.session_generation = 2
        self.b.api.my_subscribe.side_effect = [{'status':1,'data':[] }]
        fetch_orders(self.b.api, first_page=evidence)
        self.assertEqual(self.b.api.my_subscribe.call_count,2)

    def test_cross_account_first_page_not_reused(self):
        self.install()
        self.b.api._uid = 'other'
        manager = IdentityManager(self.store)
        self.assertEqual(manager.validate(self.b).state,'changed')
        self.assertIsNone(manager.take_first_page(self.b))

    def test_session_changes_during_login_check_do_not_reuse_response(self):
        self.install()
        self.b.client.session_generation = 1
        def response(page):
            self.b.client.session_generation += 1
            return {'status':1,'data':[]}
        self.b.api.my_subscribe.side_effect = response
        manager = IdentityManager(self.store)
        self.assertEqual(manager.validate(self.b).state,'invalid')
        self.assertIsNone(manager.take_first_page(self.b))

    def test_old_first_page_is_fetched_again(self):
        self.install()
        manager = IdentityManager(self.store)
        manager.validate(self.b)
        evidence = manager.take_first_page(self.b)
        evidence.created -= 11
        self.b.api.my_subscribe.side_effect = [{'status':1,'data':[]}]
        fetch_orders(self.b.api,first_page=evidence)
        self.assertEqual(self.b.api.my_subscribe.call_count,2)

    def test_forced_renewal_then_success_checks_new_lists_once(self):
        self.install()
        self.store.data['identity-preferences'] = {'auto_login':True}
        with patch('identity.IdentityManager.renew',return_value=SimpleNamespace(state='local')) as renew:
            self.features.validate_client(self.b,target_days=('2026-12-18',),queue_courts=self.courts,renew_expired=True)
        renew.assert_called_once()
        self.assertEqual([c.kwargs['page'] for c in self.b.api.my_subscribe.call_args_list],[1,2])

    def test_forced_renewal_needs_authorization_and_never_uses_old_page(self):
        self.install()
        with patch('identity.IdentityManager.renew') as renew:
            with self.assertRaises(SafeError):
                self.features.validate_client(self.b,renew_expired=True)
        renew.assert_not_called()

    def test_following_page_with_other_identity_cannot_unlock(self):
        self.install()
        self.b.api.my_subscribe.side_effect = [
            {'status':1,'data':self.rows},
            {'status':1,'data':[raw('other',uid='other-uid')]},
            {'status':1,'data':[]}]
        with self.assertRaises(OrdersError):self.validate()
        with self.b._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM order_slots').fetchone()[0],1)
