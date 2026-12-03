#!/bin/zsh
# Fresh legacy fixtures isolate component/fact regression from the new user-choice gate.
# Never call this helper for a user presentation; tests/layout_review_gate covers required projects.
set -eu
SKILL="${0:A:h:h:h}"
zsh "$SKILL/scripts/stock_demo.sh" "$@"
node -e 'const fs=require("fs"),p=process.argv[1],d=JSON.parse(fs.readFileSync(p,"utf8"));delete d.layoutReview;d.testFixture="legacy-layout-regression";fs.writeFileSync(p,JSON.stringify(d,null,2)+"\n")' "$1/deck.json"
