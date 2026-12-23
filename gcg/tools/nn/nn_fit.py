import nn_train as T,pickle,time,sys
o=sys.argv[1]; d=T.prep(sys.argv[2:]); pickle.dump(d,open("nn_work/prep.pkl","wb"),protocol=5); t=time.time(); print(len(d["z"]),flush=True)
n=T.train(d,ep=7,hs=20,us=20,h1=48,h2=20); T.export(n,o+"a.json",{}); print("a",time.time()-t,flush=True)
d["tz"]=T.td(n,d,.7); print("TD目標",flush=True)
m=T.train(d,ep=7,hs=20,us=20,h1=48,h2=20,seed=1); T.export(m,o+"b.json",{}); print("b",time.time()-t)
pickle.dump((m.P,m.mu,m.sd),open(o+"b.pkl","wb"))
