#!/bin/sh
# Opens the built app once: its window must show the studies, and its server must end with it.
set -eu
page() { curl -fs http://127.0.0.1:9333/json; }
home=$(mktemp -d)
HOME=$home "$1" --user-data-dir="$home/profile" --remote-debugging-port=9333 &
app=$!
for _ in $(seq 120); do
  if page | grep -q '"url": "http://127.0.0.1:8460/home"'; then opened=yes; break; fi
  sleep 1
done
page || true
[ "${opened:-}" ] || { kill $app; echo "The window never showed the studies."; exit 1; }
ls "$home/StudyLoop"
kill $app
for _ in $(seq 20); do
  curl -fs http://127.0.0.1:8460/health >/dev/null || { echo "$1 works."; exit 0; }
  sleep 1
done
echo "The server is still there after the app has gone."
exit 1
