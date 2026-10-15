# -*- coding: utf-8 -*-
"""Prueft den Datenabruf und den Livestrom von sr ohne Oberflaeche."""
import imp, sys, os, subprocess, time
from PySide.QtCore import QTimer
from PySide.QtGui import QApplication

SKRIPT = sys.argv[1] if len(sys.argv) > 1 else '/opt/sr/sr'
app = QApplication([])
m = imp.load_source('srmod', SKRIPT)

print "--- 1) Datenabruf (ging bisher an Akamai 403 zugrunde)"
data = m.Sr()._fetchUrl("https://api.sr.se/api/v2/channels?format=json") \
    if hasattr(m, 'Sr') else None
if data is None:
    # Klassennamen finden
    import inspect
    klassen = [k for k, v in vars(m).items()
               if inspect.isclass(v) and hasattr(v, '_fetchUrl')]
    print "    Klasse:", klassen
    helper = getattr(m, klassen[0])()
    data = helper._fetchUrl("https://api.sr.se/api/v2/channels?format=json")
else:
    helper = m.Sr()
print "    %d Bytes zurueck" % len(data or '')
if not data:
    print "RESULT: Datenabruf leer"
    sys.exit(1)

print "--- 2) Livestrom P1 durch den Vermittler"
state = {}
def onUrl():
    if 'url' in state: return
    state['url'] = helper.playUrl if hasattr(helper, 'playUrl') else helper._playUrl
    print "    playUrl: %r" % state['url']
    QTimer.singleShot(100, pull)
helper.playUrlChanged.connect(onUrl)

def pull():
    url = state['url']
    if not url.startswith('http'):
        print "    keine http-Adresse"; app.quit(); return
    out='/home/user/srpull.bin'
    if os.path.exists(out): os.remove(out)
    p = subprocess.Popen(['/opt/wunderw/bin/wget','-q','-O',out,url])
    t0=time.time()
    while time.time()-t0 < 10: time.sleep(0.5)
    p.terminate(); time.sleep(0.5)
    try: p.kill()
    except Exception: pass
    state['bytes'] = os.path.getsize(out) if os.path.exists(out) else 0
    print "    %d Bytes in 10 s durch den Vermittler" % state['bytes']
    app.quit()

helper.playChannel(132)
QTimer.singleShot(40000, lambda: (state.get('url') is None) and app.quit())
app.exec_()
print "=== RESULT bytes=%r" % state.get('bytes')
sys.exit(0 if state.get('bytes') else 1)
