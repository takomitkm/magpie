"""Scan all profiles in a directory and emit one summary JSON + console table."""
import json, os, sys, glob
from collections import Counter
d=sys.argv[1]
out=[]
for prof in sorted(glob.glob(os.path.join(d,'profile-*.json'))):
    try:
        dta=json.load(open(prof,encoding='utf-8'))
    except Exception as e:
        out.append({'profile':os.path.basename(prof),'error':str(e)[:100]}); continue
    agg=Counter(); styles=[]; fontmarkers=[]
    for p in dta.get('processes',[]):
        for t in p.get('threads',[]):
            st=t.get('stringTable',[]); ft=t.get('frameTable',{}).get('data',[]); stk=t.get('stackTable',{}).get('data',[])
            keys=['InitializeFamily','FindFontForChar','MakeTextRun','BuildTextRunsScanner',
                  'nsTableWrapperFrame::Reflow','ContentRangeInserted','DoFlushPendingNotifications','ProcessReflowCommands']
            for row in t.get('samples',{}).get('data',[]):
                if not isinstance(row,list) or len(row)<2 or row[0] is None: continue
                si=row[0]; dep=0; seen=set()
                while si is not None and dep<200:
                    e=stk[si]; fi=e[1] if isinstance(e,list) else e.get('frame')
                    if fi is not None and fi<len(ft) and isinstance(ft[fi],list):
                        loc=ft[fi][0]; s=st[loc] if isinstance(loc,int) and loc<len(st) else (loc if isinstance(loc,str) else '')
                        for k in keys:
                            if k in s and k not in seen: agg[k]+=1; seen.add(k)
                    si=e[0] if isinstance(e,list) else e.get('prefix'); dep+=1
            for row in t.get('markers',{}).get('data',[]):
                if not isinstance(row,list): continue
                n=st[row[0]] if isinstance(row[0],int) else str(row[0])
                data=row[5] if len(row)>5 else None
                if n=='Styles' and isinstance(data,dict) and 'elementsStyled' in data:
                    dur=(row[2]-row[1]) if isinstance(row[2],(int,float)) else 0
                    styles.append({'dur':round(dur,1),**{k:data.get(k) for k in ['elementsTraversed','elementsStyled','stylesShared']}})
                if 'font' in n.lower() or 'rebuild' in n.lower(): fontmarkers.append(n[:60])
    rec={'profile':os.path.basename(prof),'samples':dict(agg),
         'max_style':max((s['dur'] for s in styles),default=0),
         'style_styled_total':sum(s['elementsStyled'] or 0 for s in styles),
         'font_markers':fontmarkers[:5]}
    out.append(rec)
    print('%-40s init=%-4d text=%-4d tableref=%-4d maxstyle=%6.1fms styled=%d'%(
        rec['profile'],agg.get('InitializeFamily',0),agg.get('MakeTextRun',0),
        agg.get('nsTableWrapperFrame::Reflow',0),rec['max_style'],rec['style_styled_total']),flush=True)
json.dump(out,open(os.path.join(d,'metrics-summary.json'),'w',encoding='utf-8'),indent=1)
