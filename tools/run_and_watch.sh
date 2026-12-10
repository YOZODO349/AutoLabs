#!/bin/bash
# usage: run_and_watch.sh '["boot","arena"]' [max_polls]
U=http://127.0.0.1:47820
curl -s -X POST -H "Content-Type: application/json" -d "{\"segments\":$1}" $U/api/start; echo
for i in $(seq 1 ${2:-100}); do
  sleep 5
  s=$(curl -s $U/api/state | python -c "import sys,json;d=json.load(sys.stdin);print(d['status'])")
  [ "$s" != "running" ] && break
done
echo "status=$s"; cat "$(ls -d runs/2*/ | tail -1)run.log"
