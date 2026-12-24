import json,sys
d=json.load(open(sys.argv[1])); d["pm"]=json.loads(sys.argv[3]); d.pop("mull",None)
if len(sys.argv)>4: d["mull"]=json.load(open(sys.argv[4]))
json.dump(d,open(sys.argv[2],"w"))
