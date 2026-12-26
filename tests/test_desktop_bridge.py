"""Isolated end-to-end JSONL tests use the actual hidden Tk controller."""
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest


class BridgeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bootstrap="""from desktop_bridge import Bridge
from orders import OfficialOrder
b=Bridge(True)
b.f.orders.records=(OfficialOrder('private-order-id','private-order-number','2099-01-01','19:30-21:00','周四','翔安','翔安健身房','16','14','private-area','active','有效'),)
b.f.orders.render()
b.run()
"""
        cls.proc=subprocess.Popen([sys.executable,'-X','utf8','-c',bootstrap],
            cwd=Path(__file__).resolve().parents[1],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

    @classmethod
    def request(cls,action,**extra):
        cls.proc.stdin.write(json.dumps(dict(action=action,**extra))+'\n');cls.proc.stdin.flush()
        line=cls.proc.stdout.readline()
        if not line:raise AssertionError('Bridge exited prematurely '+cls.proc.stderr.read())
        return json.loads(line)

    @classmethod
    def tearDownClass(cls):
        if cls.proc.poll() is None:
            cls.request('exit')
        cls.proc.wait(timeout=10)
        stderr=cls.proc.stderr.read()
        if cls.proc.returncode!=0 or stderr:raise AssertionError(f'Bridge cleanup {cls.proc.returncode}: {stderr}')
        for stream in (cls.proc.stdin,cls.proc.stdout,cls.proc.stderr):stream.close()

    def test_01_snapshot_real_controller_and_safe_slots(self):
        state=self.request('snapshot')
        self.assertTrue(state['offline'])
        self.assertEqual(len(state['slots']),14)
        self.assertEqual(len(state['dates']),2)
        self.assertEqual(set(state['slots'][0]),{'date','time','remaining','selected','max_count','occupation','label','area_name','paid','locked'})
        self.assertFalse(state['has_session'])

    def test_01b_nonempty_official_order_public_details(self):
        state=self.request('snapshot')
        record=state['orders']['records'][0]
        self.assertRegex(state["orders"]["scope_key"], r"^[0-9a-f]{64}$")
        self.assertEqual(state["orders"]["scope_key"], self.request("snapshot")["orders"]["scope_key"])
        self.assertIn('翔安健身房',record['details'])
        self.assertEqual(record['status'],'有效')
        self.assertEqual(set(record),{'date','week','time','campus','venue','status','details','cancel_key','qr_payload','display_key','order_key'})
        self.assertRegex(record["cancel_key"],r"^[0-9a-f]{64}$")
        self.assertRegex(record["display_key"],r"^[0-9a-f]{64}$")
        self.assertRegex(record["order_key"],r"^[0-9a-f]{64}$")
        self.assertEqual(record["qr_payload"], "")
        self.assertIn("error",self.request("order_cancel",key=record["cancel_key"]))
        for private in ('private-order-id','private-order-number','private-area'):
            self.assertNotIn(private,json.dumps(state))

    def test_02_selection_and_day_copy(self):
        day=date.today().isoformat();tomorrow=(date.today()+timedelta(days=1)).isoformat()
        state=self.request('selection',day=day,times=['08:30-10:00'],priority='earliest',poll_seconds=12)
        self.assertNotIn('error',state)
        self.assertEqual(state['poll_seconds'],12)
        state=self.request('copy_day',source=day,target=tomorrow)
        self.assertEqual(state['day_times'][day],state['day_times'][tomorrow])
        state=self.request('selection',day=day,priority='latest')
        self.assertEqual(state['day_times'][day]['times'],['08:30-10:00'])
        state=self.request('selection',day=day,times=['19:30-21:00'])
        self.assertEqual(state['day_times'][day]['priority'],'latest')

    def test_02b_invalid_selection_is_atomic(self):
        before=self.request('snapshot')
        state=self.request('selection',poll_seconds=42,both_days=False,times=['unknown'])
        self.assertIn('error',state)
        for key in ('poll_seconds','both_days','date','times','day_times'):
            self.assertEqual(state[key],before[key])
        self.assertIn('error',self.request('selection',date='2099-01-01'))
        self.assertIn('error',self.request('copy_day',source='2099-01-01',target=date.today().isoformat()))

    def test_05b_identity_preferences_and_event_filters(self):
        state=self.request('identity_save',values={'account':'local-account-note','remember_account':True,'auto_login':False})
        self.assertNotIn('error',state)
        self.assertTrue(state['settings']['identity']['remember_account'])
        self.assertNotIn('local-account-note',json.dumps(state))
        state=self.request('events_save',values={'network_down':True})
        self.assertTrue(state['settings']['events']['network_down'])

    def test_03_secrets_only_revealed_individually(self):
        state=self.request('settings_save',values={'hook':'https://open.feishu.cn/open-apis/bot/v2/hook/bridge-private-test','secret':'bridge-secret-test','notifications':False})
        self.assertNotIn('error',state)
        self.assertTrue(state['settings']['hook_configured'])
        self.assertTrue(state['settings']['secret_configured'])
        self.assertNotIn('bridge-private-test',json.dumps(state))
        self.assertNotIn('bridge-secret-test',json.dumps(state))
        state=self.request('channels_save',values={'token':'bridge-pushplus-private-test'})
        self.assertNotIn('error',state)
        self.assertTrue(state['settings']['channels']['token_configured'])
        self.assertNotIn('bridge-pushplus-private-test',json.dumps(state))
        for key,expected in [('hook','https://open.feishu.cn/open-apis/bot/v2/hook/bridge-private-test'),
                             ('secret','bridge-secret-test'),('token','bridge-pushplus-private-test')]:
            self.assertEqual(self.request('secret_reveal',field=key),{'value':expected})
            self.assertNotIn(expected,json.dumps(self.request('snapshot')))
        for key in ['sid','account','__dict__',None]:
            self.assertEqual(set(self.request('secret_reveal',field=key)),{'error'})
        state=self.request('channels_save',values={'token':''})
        self.assertTrue(state['settings']['channels']['token_configured'])
        self.assertFalse(self.request('channels_clear_token')['settings']['channels']['token_configured'])
        self.assertEqual(self.request('secret_reveal',field='token'),{'value':''})

    def test_03b_shared_times_matches_original_controller(self):
        day=date.today().isoformat()
        self.request('selection',date=day,day=day,times=['08:30-10:00'],priority='earliest')
        state=self.request('settings_save',values={'shared_times':True})
        self.assertNotIn('error',state)
        self.assertEqual(state['times'],['08:30-10:00'])
        self.assertEqual(state['priority'],'earliest')
        self.request('settings_save',values={'shared_times':False})

    def test_03c_invalid_policy_is_atomic(self):
        # The channel outbox publishes its initial queue counts asynchronously.
        # Wait for that snapshot before comparing every setting across rejection.
        deadline=time.monotonic()+5
        while True:
            before=self.request('snapshot')
            statuses=before['settings']['channels']['status']
            if statuses and all(value.endswith('；待发0 / 送达未知0 / 本轮耗尽0') for value in statuses.values()):break
            if time.monotonic()>=deadline:self.fail('channel initial queue snapshot was not ready')
        state=self.request('settings_save',values={'cutoff':'invalid','continuous':True,'secret':'must-not-be-written'})
        self.assertIn('error',state)
        self.assertEqual(state['settings'],before['settings'])
        self.assertEqual(state['times'],before['times'])
        self.assertNotIn('must-not-be-written',json.dumps(state))

    def test_04_plans_and_rules(self):
        state=self.request('plan_preview',values={'mode':'weekly','open_time':'07:00','weekdays':'1,2,3,4,5','offset':'1','window':'15','preflight':'5','exceptions':''})
        self.assertNotIn('error',state)
        self.assertNotIn('window',state['plan'])
        self.assertIn('入场',state['plan']['preview'])
        state=self.request('day_rule',values={'rule_day':'1','rule_times':'08:30-10:00','rule_priority':'earliest','rule_rest':False})
        self.assertEqual(state['plan']['status'],'该入场日规则已保存')
        self.assertEqual(state['plan']['day_rules']['1'],dict(times=['08:30-10:00'],priority='earliest',rest=False))
        day='2099-05-11'
        state=self.request('day_rule',values={'rule_day':day,'rule_times':'10:00-11:30,12:00-13:30','rule_priority':'latest','rule_rest':False})
        self.assertEqual(state['plan']['day_rules'][day]['times'],['10:00-11:30','12:00-13:30'])
        self.assertIn('error',self.request('day_rule',values={'rule_day':day,'rule_times':'10:30-12:00','rule_priority':'latest','rule_rest':False}))
        self.assertIn('error',self.request('plan_preview',values={'exceptions':day+'=0'}))
        state=self.request('plan_preview',values={'exceptions':'2099-05-12=0,2099-05-13=1'})
        self.assertEqual(state['plan']['exceptions'],'2099-05-12=0,2099-05-13=1')
        self.assertIn('error',self.request('day_rule',values={'rule_day':'2099-05-12','rule_rest':True}))
        self.assertEqual(self.request('snapshot')['plan'],state['plan'])

    def test_04b_invalid_plan_preserves_valid_form(self):
        before=self.request('snapshot')['plan']
        for action,values in [('plan_preview',{'mode':'invented'}),('plan_save',{'window':'500','open_time':'no-time'})]:
            state=self.request(action,values=values)
            self.assertIn('error',state)
            self.assertEqual(state['plan'],before)
        self.assertIn('error',self.request('day_rule',values={'rule_day':'not-a-day','rule_times':'bad'}))
        self.assertEqual(self.request('snapshot')['plan'],before)

    def test_05_orders_stats_and_reminders(self):
        state=self.request('orders_refresh')
        self.assertIn('请先登录',state['orders']['status'])
        state=self.request('orders_filter',kind='全部记录')
        self.assertEqual(state['orders']['kind'],'全部记录')
        state=self.request('orders_page',amount=1)
        self.assertEqual(state['orders']['page'],1)
        state=self.request('stats_refresh',days=30)
        self.assertNotIn('error',state)
        self.assertEqual(state['stats']['days'],30)
        state=self.request('stats_retention',days=60)
        self.assertEqual(state['stats']['retention'],'60')
        state=self.request('reminders_save',values={'enabled':False,'minutes':'30','desktop':True,'feishu':False,'wechat':False,'system':False})
        self.assertNotIn('error',state)
        self.assertEqual(state['settings']['reminders']['minutes'],30)
        self.assertIn('error',self.request('reminders_save',values={'enabled':True,'minutes':'0'}))

    def test_06_requests_reject_invalid_and_external_actions(self):
        for action,extra in [('unknown',{}),('selection',{'poll_seconds':0}),('selection',{'times':['invented']}),('notification_test',{'channel':'windows'}),('runtime_save',{'values':{'startup':True}}),('start',{}),('settings_save',{'values':{'session':'bad'}})]:
            with self.subTest(action=action):self.assertIn('error',self.request(action,**extra))
        self.assertFalse(self.request('snapshot')['runtime']['settings']['startup'])
        self.assertIn('error',self.request('diagnostics'))
        self.assertIn('error',self.request('events_save',values={'not_an_event':True}))

    def test_09_native_confirmation_foreground_owner(self):
        script="""import logging
from tkinter import messagebox
calls=[]
def native_stub(*args,**options):
    host=options['parent']
    assert host.winfo_toplevel() is host
    assert bool(host.attributes('-topmost'))
    assert host.attributes('-alpha')==0
    assert host.winfo_exists()
    calls.append(host)
    return 'no'
messagebox._show=native_stub
from desktop_bridge import Bridge
b=Bridge(True)
assert messagebox.askyesno('Test','Test',parent=b.app) is False
assert len(calls)==1 and not calls[0].winfo_exists()
b.exit()
logging.shutdown()
b.temp.cleanup()
print('dialog-owner-ok')
"""
        result=subprocess.run([sys.executable,'-X','utf8','-c',script],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stderr,'')
        self.assertEqual(result.stdout.strip(),'dialog-owner-ok')

    def test_08_exit_guard_preserves_inflight_work(self):
        from desktop_bridge import Bridge
        from types import SimpleNamespace
        messages=[];called=[]
        bridge=Bridge.__new__(Bridge)
        bridge.app=SimpleNamespace(submitting=True,status=SimpleNamespace(set=messages.append),exit_app=lambda:called.append('exit'))
        bridge.closed=False;bridge.visible=False;bridge.revision=0
        self.assertFalse(bridge.exit())
        self.assertFalse(bridge.closed)
        self.assertTrue(bridge.visible)
        self.assertEqual(called,[])
        self.assertIn('提交中',messages[-1])
        bridge.offline=False;bridge.f=SimpleNamespace()
        bridge.app.status.get=lambda:messages[-1]
        with self.assertRaisesRegex(ValueError,'提交中'):
            bridge.dispatch({'action':'window_close'})
        self.assertFalse(bridge.closed)
        self.assertEqual(called,[])

    def test_07_eof_shutdown(self):
        result=subprocess.run([sys.executable,'-X','utf8','desktop_bridge.py','--offline'],input='{"action":"snapshot"}\n',
            text=True,encoding='utf-8',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stderr,'')
        lines=[json.loads(line) for line in result.stdout.splitlines()]
        self.assertFalse(lines[0]['closed'])
        self.assertTrue(lines[-1]['closed'])


if __name__=='__main__':unittest.main()
