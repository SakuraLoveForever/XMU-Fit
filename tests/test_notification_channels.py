import tempfile,time,threading,sqlite3
from pathlib import Path
import unittest
from unittest.mock import Mock,patch
import auth
from notification_channels import NotificationHub,pushplus_send,PUSH_URL
class ChannelTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=patch.object(auth,'ROOT',Path(self.tmp.name)/'private');self.root.start()
  self.now=1000.;self.sender=Mock(return_value='accepted');self.provider=Mock(return_value=True)
  self.hub=NotificationHub(Path(self.tmp.name)/'out.sqlite3',windows_provider=self.provider,pushplus_sender=self.sender,clock=lambda:self.now,reminder_guard=lambda m,c:'allow',reminder_local_guard=lambda m,c:'allow')
 def tearDown(self):self.hub.close();self.root.stop();self.tmp.cleanup()
 def drain(self,until=None):
  for _ in range(200):
   time.sleep(.01)
   self.hub.tick()
   with self.hub._lock:workers=[t for _,t in self.hub._workers.values()]
   if not workers and self.hub._intake.unfinished_tasks==0 and not self.hub._outbox_busy:
    time.sleep(.12)
    self.hub.tick()
    with self.hub._lock:again=list(self.hub._workers.values())
    if not again and (until is None or until()):return
   for t in workers:t.join(.02)
  self.fail('notification queue did not reach the expected idle state')
 def metadata(self,day='2026-12-17'):
  return dict(account='a'*64,order_identity='b'*64,date=day,time='19:30-21:00')
 def enable(self,**kw):self.hub.configure(pushplus=True,windows=True,token='offline-token-marker',**kw)
 def emit(self,kind='booking_success'):return self.hub.emit(kind,'private-account-marker','2026-12-17','厦大体育','模拟预约消息')
 def test_off_and_missing_token(self):
  self.assertEqual(self.emit(),0)
  with self.assertRaises(ValueError):self.hub.configure(pushplus=True)
  self.sender.assert_not_called();self.provider.assert_not_called()
 def test_two_channels_dedup_and_native_mainthread(self):
  self.enable();seen=[]
  self.hub.windows_provider=lambda *a:seen.append(threading.current_thread()) or True
  self.assertEqual(self.emit(),2);self.drain();self.assertEqual(self.emit(),0)
  self.sender.assert_called_once();self.assertEqual(seen,[threading.main_thread()])
  self.assertTrue(all(r[3]=='accepted' for r in self.hub.history()))
 def test_delivery_result_survives_another_hub_transaction(self):
  from contextlib import contextmanager
  entered=threading.Event();release=threading.Event();saving=threading.Event()
  workers=[]
  def send(*args):
   workers.append(threading.current_thread());entered.set()
   if not release.wait(2):raise AssertionError('provider was not released')
   return 'accepted'
  self.hub.sender=Mock(side_effect=send)
  self.hub.configure(pushplus=True,windows=False,token='offline-token-marker')
  original_db=self.hub._write_db
  @contextmanager
  def observed_db():
   if threading.current_thread() in workers:saving.set()
   with original_db() as db:yield db
  with patch.object(self.hub,'_write_db',observed_db):
   try:
    self.assertEqual(self.emit(),1)
    self.assertTrue(entered.wait(1),'provider did not start')
    # Hold a genuine SQLite write transaction beyond the connection timeout.
    # Delivery has already happened and must wait to persist its result.
    with self.hub._write_db() as db:
     db.execute('BEGIN IMMEDIATE')
     db.execute("UPDATE channel_outbox SET title='held transaction'")
     release.set()
     self.assertTrue(saving.wait(1),'delivery did not attempt to persist')
     time.sleep(.3)
    workers[0].join(2)
    self.assertFalse(workers[0].is_alive())
    self.assertEqual(self.hub.history('pushplus')[0][3:5],('accepted',1))
    self.hub.sender.assert_called_once()
   finally:release.set()
 def test_unknown_protected_and_manual_retry(self):
  self.enable();self.sender.return_value='unknown';self.emit();self.drain()
  self.now+=10000;self.hub.tick();self.drain();self.assertEqual(self.sender.call_count,1)
  self.assertEqual(self.hub.retry('pushplus'),0)
  self.assertEqual(self.hub.retry('pushplus',allow_unknown=True),1);self.drain();self.assertEqual(self.sender.call_count,2)
 def test_retry_cap_five_and_persist(self):
  self.enable();self.sender.return_value='retry';self.emit();self.drain()
  for _ in range(7):self.now+=2000;self.hub.tick();self.drain()
  self.assertEqual(self.sender.call_count,5)
  row=self.hub.history('pushplus')[0];self.assertEqual(row[4],5)
  self.hub.close();self.hub=NotificationHub(self.hub.path,windows_provider=self.provider,pushplus_sender=self.sender,clock=lambda:self.now)
  self.hub.tick();self.drain();self.assertEqual(self.sender.call_count,5)
 def test_private_dpapi_no_plaintext(self):
  self.enable();self.emit();self.drain()
  raw=self.hub.path.read_bytes()
  for x in [b'offline-token-marker',b'private-account-marker']:self.assertNotIn(x,raw)
  protected=(auth.ROOT/'notification-channels.bin').read_bytes();self.assertNotIn(b'offline-token-marker',protected)
  self.hub.clear_token();self.assertFalse(self.hub.settings['pushplus']);self.assertEqual(auth.load('notification-channels')['token'],'')
 def test_blocked_push_does_not_block_native(self):
  self.enable();release=threading.Event();entered=threading.Event()
  def send(*a):entered.set();release.wait(2);return 'unknown'
  self.hub.sender=send
  try:
   self.emit();self.assertTrue(entered.wait(.5));self.hub.tick()
   for _ in range(20):self.hub.tick();time.sleep(.01)
   self.provider.assert_called_once()
  finally:release.set();self.drain()
 def test_rejected_and_restricted_disable_push(self):
  self.enable();self.sender.return_value='restricted';self.emit();self.drain()
  self.assertFalse(self.hub.settings['pushplus']);self.now+=1000;self.emit('booking_success');self.drain();self.assertEqual(self.sender.call_count,1)
 def test_clear_pending_tombstones(self):
  self.enable();self.hub.close()
  self.assertEqual(self.emit(),0)
 def test_category_and_event_filters_precise_channel(self):
  self.enable()
  categories={k:dict(v) for k,v in self.hub.categories.items()};categories['events']={'pushplus':True,'windows':True}
  events={k:dict(v) for k,v in self.hub.event_filters.items()};events['login_expired']['windows']=False
  self.hub.configure(pushplus=True,windows=True,categories=categories,events=events)
  self.assertEqual(self.hub.emit('login_expired','a','2026-12-17','t','b'),1)
  self.drain();self.sender.assert_called_once();self.provider.assert_not_called()
  self.assertEqual(self.hub.emit('fitness_reminder','a'*64,'2026-12-17','t','b',channels=('system',),event_id='order1',reminder_metadata=self.metadata()),1)
  self.assertEqual(self.hub.emit('fitness_reminder','a'*64,'2026-12-17','t','b',channels=('system',),event_id='order2',reminder_metadata=self.metadata()),1)
  self.drain();self.assertEqual(self.provider.call_count,2)
 def test_each_explicit_test_is_separate(self):
  self.enable();self.assertTrue(self.hub.test('pushplus'));self.assertTrue(self.hub.test('pushplus'));self.drain()
  self.assertEqual(self.sender.call_count,2);self.provider.assert_not_called()
 def test_emit_booking_caller_has_no_sqlite(self):
  self.enable();calls=[];original=self.hub._db
  def checked_db():
   calls.append(threading.current_thread())
   return original()
  with patch.object(self.hub,'_db',checked_db):
   self.assertEqual(self.emit(),2);self.drain()
  self.assertTrue(calls);self.assertTrue(all(t is not threading.main_thread() for t in calls))
 def test_clear_cancels_native_request_and_keeps_identity(self):
  self.enable();self.emit()
  for _ in range(50):
   if not self.hub._windows_requests.empty():break
   time.sleep(.01)
  self.hub.clear('windows');self.drain();self.provider.assert_not_called()
  self.assertEqual(self.hub.history('windows')[0][3],'cleared')
  self.assertEqual(self.emit(),0)
 def test_close_flushes_staged_outbox_without_sending(self):
  self.enable();self.emit();self.hub.close()
  self.assertFalse(self.hub._outbox.is_alive())
  self.assertFalse(self.hub._workers)
  self.assertEqual(len(self.hub.history()),2)
 def test_production_push_token_stdin_and_shutdown_kills(self):
  self.hub.configure(pushplus=True,token='offline-token-marker');self.hub.sender=None
  entered=threading.Event();release=threading.Event();proc=Mock();proc.returncode=1;proc.poll.return_value=None;proc.kill.side_effect=release.set
  def communicate(*args,**kwargs):entered.set();release.wait(2);return b'unknown',b''
  proc.communicate.side_effect=communicate
  with patch('notification_channels.subprocess.Popen',return_value=proc) as popen:
   self.emit();self.assertTrue(entered.wait(1));self.hub.close()
  self.assertNotIn('offline-token-marker',str(popen.call_args.args))
  self.assertIn('offline-token-marker',proc.communicate.call_args.args[0].decode())
  proc.kill.assert_called_once();self.assertFalse(self.hub._workers)
 def test_emit_does_not_wait_for_outbox_database_lock(self):
  self.enable();entered=threading.Event();release=threading.Event();done=threading.Event()
  original=self.hub._db
  def blocked_db():
   if threading.current_thread() is self.hub._outbox:
    entered.set();release.wait(2)
   return original()
  with patch.object(self.hub,'_db',blocked_db):
   self.emit();self.assertTrue(entered.wait(1))
   def emit_other():
    self.hub.emit('booking_success','other','2026-12-17','t','b');done.set()
   thread=threading.Thread(target=emit_other);thread.start()
   try:self.assertTrue(done.wait(.2),'emit waited for a blocked outbox database')
   finally:release.set();thread.join(1)
   self.drain()
 def test_disable_category_pauses_existing_pending(self):
  self.enable()
  with self.hub._lock:
   self.emit()
   categories={k:dict(v) for k,v in self.hub.categories.items()};categories['booking_success']={'pushplus':False,'windows':False}
   self.hub.configure(pushplus=True,windows=True,categories=categories)
  self.drain();self.sender.assert_not_called();self.provider.assert_not_called()
  categories['booking_success']={'pushplus':True,'windows':True}
  self.hub.configure(pushplus=True,windows=True,categories=categories)
  self.drain();self.sender.assert_called_once();self.provider.assert_called_once()
 def test_manual_retry_after_exhaustion_new_budget_audited(self):
  def saved_retry(attempt):
   rows=self.hub.history('pushplus')
   return bool(rows) and rows[0][3:5]==('retry',attempt)
  self.enable();self.sender.return_value='retry';self.emit()
  self.drain(until=lambda:saved_retry(1))
  # Keep the simulated clock fixed until this retry has actually completed.
  # An idle gap can precede the outbox thread's next scheduling pass.
  for attempt in range(2,6):
   self.now+=2000;self.drain(until=lambda:saved_retry(attempt))
  self.assertEqual(self.sender.call_count,5)
  self.assertEqual(self.hub.retry('pushplus'),1);self.drain(until=lambda:saved_retry(1));self.assertEqual(self.sender.call_count,6)
  with self.hub._db() as db:self.assertEqual(db.execute('SELECT previous_attempts FROM channel_retry_audit').fetchone()[0],5)
 def test_history_limit_visible(self):
  self.enable();self.hub._seen={str(i) for i in range(1000)}
  self.assertEqual(self.emit(),0);self.assertIn('1000',self.hub.status['pushplus'])
 def test_malformed_saved_settings_fall_back(self):
  from types import SimpleNamespace
  for config in [[],3,{'categories':[],'events':'bad','token':{}},{'categories':{'events':3}}]:
   service=NotificationHub(Path(self.tmp.name)/('bad'+str(id(config))+'.sqlite3'),storage=SimpleNamespace(load=lambda n,c=config:c,save=Mock()))
   try:self.assertFalse(service.settings['pushplus'])
   finally:service.close()
 def test_restart_enabled_status_not_closed(self):
  self.enable();self.hub.close();self.hub=NotificationHub(self.hub.path)
  time.sleep(.15)
  self.assertNotIn('渠道关闭',self.hub.status['pushplus']);self.assertIn('待发',self.hub.status['pushplus'])
 def test_explicit_channel_test_bypasses_disabled_business_categories(self):
  self.enable();categories={k:{c:False for c in ('pushplus','windows')} for k in self.hub.categories}
  self.hub.configure(pushplus=True,windows=True,categories=categories)
  self.assertTrue(self.hub.test('pushplus'));self.drain();self.sender.assert_called_once()
 def test_disabled_success_heads_do_not_block_reminders_and_restore(self):
  self.enable()
  with self.hub._lock:
   for day in ('2026-12-18','2026-12-19'):
    self.assertEqual(self.hub.emit('booking_success','a',day,'success','body'),2)
    self.now+=1
   categories={k:dict(v) for k,v in self.hub.categories.items()}
   categories['booking_success']={c:False for c in ('pushplus','windows')}
   self.hub.configure(pushplus=True,windows=True,categories=categories)
   self.assertEqual(self.hub.emit('fitness_reminder','a'*64,'2026-12-20','reminder','body',reminder_metadata=self.metadata('2026-12-20')),2)
  self.drain()
  self.assertEqual(self.sender.call_count,1,'disabled success rows blocked the enabled reminder')
  self.assertEqual(self.provider.call_count,1)
  heads=[r for r in self.hub.history() if r[1]=='booking_success']
  self.assertEqual(len(heads),4);self.assertTrue(all(r[3:] == ('pending',0) for r in heads))
  categories['booking_success']={c:True for c in ('pushplus','windows')}
  self.hub.configure(pushplus=True,windows=True,categories=categories)
  self.drain();self.assertEqual(self.sender.call_count,3);self.assertEqual(self.provider.call_count,3)
  self.assertTrue(all(r[3]=='accepted' for r in self.hub.history()))
 def test_disabled_event_heads_do_not_block_other_kind_or_channel_test(self):
  self.enable()
  categories={k:dict(v) for k,v in self.hub.categories.items()};categories['events']={c:True for c in ('pushplus','windows')}
  self.hub.configure(pushplus=True,windows=True,categories=categories)
  with self.hub._lock:
   for day in ('2026-12-18','2026-12-19'):
    self.assertEqual(self.hub.emit('login_expired','a',day,'expired','body'),2);self.now+=1
   filters={k:dict(v) for k,v in self.hub.event_filters.items()};filters['login_expired']={c:False for c in ('pushplus','windows')}
   self.hub.configure(pushplus=True,windows=True,categories=categories,events=filters)
   self.hub.emit('network_recovered','a','2026-12-20','recovered','body')
   self.assertTrue(self.hub.test('pushplus'));self.assertTrue(self.hub.test('windows'))
  self.drain();self.assertEqual(self.sender.call_count,2);self.assertEqual(self.provider.call_count,2)
  self.assertTrue(all(r[3:] == ('pending',0) for r in self.hub.history() if r[1]=='login_expired'))
 def test_two_inflight_workers_cap_and_other_channel_progress(self):
  self.enable();release=threading.Event();two_started=threading.Event();guard=threading.Lock()
  active=0;peak=0
  def blocking_sender(*args):
   nonlocal active,peak
   with guard:
    active+=1;peak=max(peak,active)
    if active==2:two_started.set()
   try:release.wait(3);return 'accepted'
   finally:
    with guard:active-=1
  self.hub.sender=blocking_sender
  try:
   with self.hub._lock:
    for i in range(3):self.hub.emit('fitness_reminder','a'*64,'2026-12-20','reminder','body',event_id=str(i),reminder_metadata=self.metadata('2026-12-20'))
   self.assertTrue(two_started.wait(1))
   for _ in range(50):
    self.hub.tick();time.sleep(.01)
    if self.provider.call_count==3:break
   self.assertEqual(self.provider.call_count,3,'PushPlus in-flight workers blocked Windows')
   with self.hub._lock:self.assertEqual(sum(c=='pushplus' for c,t in self.hub._workers.values()),2)
   rows=self.hub.history('pushplus');self.assertEqual(sum(r[3]=='pending' for r in rows),1)
   self.assertEqual(peak,2)
  finally:release.set();self.drain()
  self.assertEqual(len(self.hub.history('pushplus')),3)
  self.assertTrue(all(r[3]=='accepted' for r in self.hub.history('pushplus')))
  self.assertLessEqual(peak,2)
 def test_api_contract_and_codes(self):
  with patch('notification_channels.requests.Session') as factory:
   session=factory.return_value.__enter__.return_value
   response=Mock(status_code=200);session.post.return_value=response
   for code,result in [(200,'accepted'),(500,'retry'),(900,'restricted'),(903,'token_invalid'),(905,'verification_required'),(999,'rejected'),(123,'unknown')]:
    response.json.return_value={'code':code,'data':'never-log-marker'}
    self.assertEqual(pushplus_send('only-body','title','body'),result)
   args,kwargs=session.post.call_args;self.assertEqual(args[0],PUSH_URL);self.assertNotIn('only-body',args[0]);self.assertFalse(kwargs['allow_redirects']);self.assertEqual(kwargs['json']['channel'],'wechat');self.assertEqual(kwargs['json']['template'],'txt')
   session.post.side_effect=TimeoutError('secret');self.assertEqual(pushplus_send('x','t','b'),'unknown')
 def test_interrupted_sending_unknown_on_restart(self):
  self.enable();self.emit();self.drain()
  with self.hub._db() as db:db.execute("UPDATE channel_outbox SET state='sending' WHERE channel='pushplus'")
  self.hub.close();self.hub=NotificationHub(self.hub.path,windows_provider=self.provider,pushplus_sender=self.sender)
  self.hub.tick();self.drain();self.assertEqual(self.hub.history('pushplus')[0][3],'unknown');self.assertEqual(self.sender.call_count,1)
 def test_ui_token_mask_and_cleanup(self):
  import tkinter as tk
  from notification_channels_view import NotificationChannelsView
  root=tk.Tk();root.withdraw()
  try:
   view=NotificationChannelsView(root,self.hub);view.pack();root.update_idletasks()
   self.assertFalse(any(v.get() for v in view.values.values()));view.destroy();root.update_idletasks();del view;__import__('gc').collect()
  finally:root.destroy()
if __name__=='__main__':unittest.main()
