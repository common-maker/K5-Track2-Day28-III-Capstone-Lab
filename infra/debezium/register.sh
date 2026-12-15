#!/bin/sh
set -eu
curl -fsS --retry 10 --retry-all-errors -X PUT -H "Content-Type: application/json" \
  --data-binary @/opt/day28/connector.json.tmpl -o /dev/null \
  http://connect:8083/connectors/vin-postgres-cdc/config
