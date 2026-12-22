"""Word error rate quoted in the report: real Whisper output against the script of the synthetic meeting."""
import json,re,unicodedata
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
g=json.load(open(ROOT / 'src/katib/demo_data/transcript.gold.json', encoding='utf-8'))['segments']
h=json.load(open(ROOT / 'report_assets/evidence/synthetic_meeting_whisper_transcript.json', encoding='utf-8'))['segments']
rep={"twentieth":"20th","fifth":"5th","three hundred":"300","twenty-eighth":"28th","twenty-second":"22nd","vingt-deux":"22","okay":"ok"," six ":" 6 "}
def n(s):
    s=s.lower()
    for a,b in rep.items(): s=s.replace(a,b)
    s=''.join(c for c in unicodedata.normalize('NFD',s) if not unicodedata.combining(c)).replace("'"," ")
    return re.findall(r'\w+',s)
def lev(a,b):
    d=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        p,d[0]=d[0],i
        for j,y in enumerate(b,1): p,d[j]=d[j],min(d[j]+1,d[j-1]+1,p+(x!=y))
    return d[-1]
R=sum((n(s['text']) for s in g),[]);H=sum((n(s['text']) for s in h),[])
print('WER all',lev(R,H),len(R),lev(R,H)/len(R))
used={}
for s in h:
    k=min(range(len(g)),key=lambda i:abs((g[i]['t_start']+g[i]['t_end'])/2-(s['t_start']+s['t_end'])/2))
    # assign by midpoint inside
    for i,x in enumerate(g):
        if x['t_start']-.4<= (s['t_start']+s['t_end'])/2 <=x['t_end']+.4: k=i;break
    used.setdefault(k,[]).append(s['text'])
for i,x in enumerate(g):
    a,b=n(x['text']),n(' '.join(used.get(i,[]))); print(i,lev(a,b),len(a),x['text'],'=>',' '.join(used.get(i,[])))
