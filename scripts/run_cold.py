"""Cold Firefox profile capture with profiler. Pure stdlib. GHA-safe.
Usage: python run_cold.py --tag TAG --page PAGE --firefox FF --out OUTDIR
"""
import argparse, http.server, os, socket, subprocess, threading, functools, time, json

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--tag',required=True); ap.add_argument('--page',required=True)
    ap.add_argument('--firefox',required=True); ap.add_argument('--outdir',required=True)
    a=ap.parse_args()
    os.makedirs(a.outdir,exist_ok=True)
    srvdir=os.path.dirname(a.page); page=os.path.basename(a.page)
    port=9100+hash(a.tag)%500
    handler=functools.partial(http.server.SimpleHTTPRequestHandler,directory=srvdir)
    srv=http.server.ThreadingHTTPServer(('127.0.0.1',port),handler)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    prof=os.path.join(os.environ.get('RUNNER_TEMP',os.getcwd()),'profile-'+a.tag)
    dump=os.path.join(a.outdir,'profile-%s.json'%a.tag)
    shot=os.path.join(a.outdir,'shot-%s.png'%a.tag)
    if os.path.isdir(prof):
        subprocess.run(['cmd','/c','rmdir','/s','/q',prof],capture_output=True)
    os.makedirs(prof,exist_ok=True)
    env=dict(os.environ)
    env.update(MOZ_PROFILER_STARTUP='1',MOZ_PROFILER_STARTUP_ENTRIES='30000000',
               MOZ_PROFILER_STARTUP_INTERVAL='1',
               MOZ_PROFILER_STARTUP_FEATURES='cpu,js,leaf,stackwalk,responsiveness,ipcmessages,processcpu,seqstyle',
               MOZ_PROFILER_SHUTDOWN=dump)
    t0=time.time()
    try:
        p=subprocess.run([a.firefox,'--headless','--new-instance','--no-remote','--profile',prof,
            '--screenshot',shot,'--window-size=1280,942',f'http://127.0.0.1:{port}/{page}'],
            env=env,capture_output=True,text=True,timeout=180)
        rc=p.returncode; stderr=(p.stderr or '')[-300:]
    except subprocess.TimeoutExpired:
        rc=-1; stderr='timeout'
    wall=round(time.time()-t0,2)
    srv.shutdown()
    rec={'tag':a.tag,'page':page,'rc':rc,'wall':wall,
         'profile':os.path.exists(dump),'profile_mb':round(os.path.getsize(dump)/1e6,1) if os.path.exists(dump) else 0,
         'stderr':stderr}
    with open(os.path.join(a.outdir,'run-%s.json'%a.tag),'w',encoding='utf-8') as f:
        json.dump(rec,f,indent=1)
    print(json.dumps(rec),flush=True)
    if rc!=0 or not rec['profile']:
        raise SystemExit(1)

if __name__=='__main__': main()
