"""Offline illustrative finite-horizon model and conditional pilot power. No API calls."""
import itertools, json, math
from functools import lru_cache
from pathlib import Path
import numpy as np
from scipy.stats import t
S=list(itertools.product(range(2),range(2),range(2))) # persistent, verifier blind, incorrect
COST={'check':1,'same':2,'diverse':3}; B=6; L=10.; A=2.; UNIT=.10

def parameters(null=False):
 return dict(pi=.35, blind=.25, q=[.25,.25] if null else [.25,.85], r=[.85,.85] if null else [.95,.55], f=[.10,.10] if null else [.08,.16], same=[.30,.30] if null else [.25,.90], diverse=[.25,.25] if null else [.20,.35], damage={'same':.08,'diverse':.15})

def matrices(p):
 prior=np.array([(p['pi'] if z else 1-p['pi'])*(p['blind'] if v else 1-p['blind'])*(p['q'][z] if e else 1-p['q'][z]) for z,v,e in S]); reject=np.array([p['r'][v] if e else p['f'][v] for z,v,e in S]); trans={}
 for a in COST:
  M=np.zeros((8,8))
  for i,(z,v,e) in enumerate(S):
   w=e if a=='check' else p[a][z] if e else p['damage'][a]
   M[i,S.index((z,v,1))]=w; M[i,S.index((z,v,0))]=1-w
  trans[a]=M
 return prior,reject,trans

def condition(b, likelihood):
 w=b*likelihood; prob=float(w.sum()); return prob,w/prob if prob else w

def iid_projection(p):
 # Match one-step wrong->wrong marginal among initially wrong candidates.
 pp=parameters(True); q=(1-p['pi'])*p['q'][0]+p['pi']*p['q'][1]; pp['q']=[q,q]
 for a in ['same','diverse']:
  x=((1-p['pi'])*p['q'][0]*p[a][0]+p['pi']*p['q'][1]*p[a][1])/q; pp[a]=[x,x]
 for x in ['r','f']:
  v=(1-p['blind'])*p[x][0]+p['blind']*p[x][1]; pp[x]=[v,v]
 pp['damage']=p['damage'].copy(); return pp

def policy_factory(p):
 prior,rej,T=matrices(p)
 @lru_cache(None)
 def solve(btuple,k):
  b=np.array(btuple); vals={'accept':L*float(b[1::2].sum()),'abstain':A}
  for a,c in COST.items():
   if c<=k:
    pred=b@T[a]; val=UNIT*c
    for obs in [rej,1-rej]:
     w,post=condition(pred,obs)
     if w: val+=w*solve(tuple(post),k-c)[0]
    vals[a]=val
  action=min(vals,key=vals.get); return vals[action],action
 return lambda b,k,last:solve(tuple(b),k)[1]

def evaluate(truth,assumed,choose):
 p,r,T=matrices(truth); pa,ra,Ta=matrices(assumed)
 def visit(b,ba,k,last):
  a=choose(ba,k,last)
  if a=='accept': return np.array([1-b[1::2].sum(),b[1::2].sum(),0.,0.])
  if a=='abstain': return np.array([0.,0.,1.,0.])
  c=COST[a]; assert c<=k; ans=np.array([0.,0.,0.,float(c)])
  for o in [0,1]:
   w,post=condition(b@T[a],r if o else 1-r); _,posta=condition(ba@Ta[a],ra if o else 1-ra)
   if w: ans+=w*visit(post,posta,k-c,o)
  return ans
 _,b=condition(p,r); _,ba=condition(pa,ra)
 result=visit(b,ba,B,1); assert abs(sum(result[:3])-1)<1e-9
 return dict(correct=float(result[0]),wrong=float(result[1]),abstain=float(result[2]),cost_units=float(result[3]),loss=float(L*result[1]+A*result[2]+UNIT*result[3]),first=choose(ba,B,1))

def fixed(a): return lambda b,k,last: 'accept' if last==0 else a if k>=COST[a] else 'abstain'

def scenarios():
 out={}
 for name,p in [('persistent',parameters()),('homogeneous',parameters(True))]:
  iid=iid_projection(p); full=policy_factory(p); independent=policy_factory(iid)
  results={n:evaluate(p,ass,policy) for n,ass,policy in [('full',p,full),('iid',iid,independent),('same',p,fixed('same')),('diverse',p,fixed('diverse')),('check',p,fixed('check'))]}
  assert results['full']['loss']<=min(v['loss'] for v in results.values())+1e-9
  out[name]=results
 # apply persistent-calibrated policy to homogeneous truth and vice versa; no recalibration
 for name,truth,ass in [('shift_to_homogeneous',parameters(True),parameters()),('shift_to_persistent',parameters(),parameters(True))]:
  out[name]=evaluate(truth,ass,policy_factory(ass))
 return out

def grid():
 out=[]
 for pi,blind,rho in itertools.product([.15,.35,.60],[.10,.25,.45],[.60,.80,.95]):
  p=parameters(); p['pi']=pi; p['blind']=blind; p['same'][1]=rho
  f=evaluate(p,p,policy_factory(p)); iid=iid_projection(p); i=evaluate(p,iid,policy_factory(iid))
  out.append(dict(pi=pi,blind=blind,rho=rho,full_loss=f['loss'],iid_loss=i['loss'],gain=i['loss']-f['loss'],full_wrong=f['wrong'],iid_wrong=i['wrong'],full_first=f['first'],iid_first=i['first']))
 return out

def power():
 rng=np.random.default_rng(20261214); out=[]; reps=5000
 # Conditional on n anchor failures, each task has heterogeneous repeat probability.
 # Four samples per arm; paired t test, one-sided alpha .025 per contrast.
 for n in [24,40,60,90]:
  for delta in [0.,.10,.15,.20]:
   p=.65*rng.beta(2,4,size=(reps,n))+.10
   a=rng.binomial(4,p)/4; b=rng.binomial(4,p+delta)/4; d=b-a
   se=d.std(axis=1,ddof=1)/math.sqrt(n); ts=np.divide(d.mean(1),se,out=np.zeros(reps),where=se>0)
   out.append(dict(n=n,delta=delta,power=float(np.mean(ts>t.ppf(.975,n-1)))))
 # Stress: arm-level overdispersion, beta-binomial intraclass correlation 0.25.
 for n in [40,60]:
  for delta in [0.,.15,.20]:
   p=.65*rng.beta(2,4,size=(reps,n))+.10; h=3.
   pa=rng.beta(p*h,(1-p)*h); pb=rng.beta((p+delta)*h,(1-p-delta)*h)
   d=(rng.binomial(4,pb)-rng.binomial(4,pa))/4
   se=d.std(axis=1,ddof=1)/math.sqrt(n); ts=np.divide(d.mean(1),se,out=np.zeros(reps),where=se>0)
   out.append(dict(n=n,delta=delta,power=float(np.mean(ts>t.ppf(.975,n-1))),stress='ICC .25'))
 return out

def cost():
 n=120; gen=n*(1+12); judge=2*gen
 g=gen*(3500*.09+1200*.36)/1e6; j=judge*(2500*.09+600*.36)/1e6
 return dict(items=n,gen=gen,judge=judge,calls=gen+judge,gen_usd=g,judge_usd=j,total=g+j,reserved_10pct=1.1*(g+j),retry_cap_calls=math.floor(.1*(gen+judge)),conservative_retry_cap_usd=g+j+math.floor(.1*(gen+judge))*(3500*.09+1200*.36)/1e6)
if __name__=='__main__':
 result=dict(parameters={'persistent':parameters(),'homogeneous':parameters(True),'budget':B,'wrong_loss':L,'abstain_loss':A,'unit_loss':UNIT},policy_results=scenarios(),grid=grid(),power=power(),cost=cost())
 path=Path(__file__).with_name('results.json'); path.write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
