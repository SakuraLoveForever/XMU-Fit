"""Real hidden Tauri/WebView2; no user-profile access or generated input."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
executable = root / "release" / (sys.argv[2] if len(sys.argv)>2 else "Windows") / "Fitness.exe"
def run(scale):
    with tempfile.TemporaryDirectory(prefix="xmu-layout-",ignore_cleanup_errors=True) as folder:
        opts = '--disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows'
        if scale != '1':
            # --verify applies zoom and window sizing in the native launcher.
            # A device-scale override would apply the requested scale twice.
            opts += ' --force-prefers-reduced-motion'
        env = dict(os.environ,LOCALAPPDATA=folder, TEMP=folder,TMP=folder,
                   WEBVIEW2_USER_DATA_FOLDER=str(Path(folder)/'browser'),
                   WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=opts)
        proc = subprocess.Popen([executable,'--verify','150' if scale=='1.5' else '100'],env=env,cwd=executable.parent)
        path=Path(folder)/f'fitness-{proc.pid}.json'
        try:
            proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(10)
            raise
        assert proc.returncode==0 and path.exists(),(proc.returncode,path)
        report=json.loads(path.read_text('utf-8'))
        print(scale,report.get('dpr'),report.get('reduced'),report.get('motion'),report.get('failed'))
        for row in report.get('cases',[]):
            print(row['name'],row.get('tab',''),row['width'],row['height'],row['focus'],row['failures'][:3])
        return report
reports = [run(scale) for scale in ('1','1.5')]
target=root/'validation'/('desktop-'+(sys.argv[1] if len(sys.argv)>1 else 'layout')+'.json')
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps(reports,ensure_ascii=False,indent=2),'utf-8')
for r in reports:
    assert sum(c.get("sports",False) for c in r["cases"])==9
    for name,mode in (('badmintonTime','time'),('badmintonCourt','court')):
        assert [c.get('badminton') for c in r['cases'] if c['name']==name]==[mode]*3
    assert sum(c.get("cancel",False) for c in r["cases"])==3
    assert [c['pickers'] for c in r['cases'] if c['name']=='policy']==[True]*3
    assert [c['planPickers'] for c in r['cases'] if c['name']=='plan']==[True]*3
    assert [c['afterStop'] for c in r['cases'] if c['name']=='home']==[['draining','start','refresh','submitting']]*3
    assert len(r['cases'])==45 and r['ipc']
    assert all(c['minContrast']>=4.5 for c in r['cases'])
    assert all(not c['failures'] for c in r['cases'])
    assert [c['follow'] for c in r['cases'] if c['name']=='logs']==[['all','success','error']]*3
    assert all(len(c['logViewport'])==21 for c in r['cases'] if c['name']=='logs')
    assert {(c['width'],c['height']) for c in r['cases']}=={(660,620),(860,760),(1080,800)}
    assert len({c['tab'] for c in r['cases'] if 'tab' in c})==3
    assert [c['launchSetting'] for c in r['cases'] if c['name']=='account']==[['default-on','saved-off','restored-on','other-settings-unchanged']]*3
assert reports[1]['dpr']>=1.49 and reports[1]['motion']=='none'
