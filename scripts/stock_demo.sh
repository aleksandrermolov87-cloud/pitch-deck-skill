#!/bin/zsh
# Private fixture for the installer and the component gallery. No user slide input.
set -eu
SKILL="${0:A:h:h}"
DIR="$1"
zsh "$SKILL/scripts/new_deck.sh" "$@"
(cd "$DIR" && node -e 'const fs=require("fs"), d=require("./deck.json"); delete d.layoutReview; d.testFixture="stock-demo"; fs.writeFileSync("deck.json", JSON.stringify(d,null,2))' && LAYOUT_REVIEW_PHASE=options node build.js)
