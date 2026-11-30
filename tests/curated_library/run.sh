#!/bin/zsh
set -eu
SKILL="${0:A:h:h:h}"
python3 - "$SKILL" <<'INNER'
from pathlib import Path
import json,subprocess,sys,collections
r=Path(sys.argv[1])
c=json.loads((r/'reference/curated-library/catalog.json').read_text())
assert len(c['items'])==221
assert len({x['id'] for x in c['items']})==221
assert dict(collections.Counter(x['status'] for x in c['items']))==c['summary']==dict(reference=144,revise=29,exclude=46,unreviewed=2)
for x in c['items']:
 assert not Path(x['preview']).is_absolute() and (r/x['preview']).is_file()
 assert x['status']=='unreviewed' or x['choiceSource']=='user'
active=json.loads(subprocess.check_output([sys.executable,str(r/'scripts/gallery_index.py'),'--library','curated','--json'],text=True))
assert len(active)==144 and all(x['status']=='reference' for x in active)
f=json.loads(subprocess.check_output([sys.executable,str(r/'scripts/gallery_index.py'),'--library','curated','--collection','figma','--json'],text=True))
assert {x['id'] for x in f}=={f'figma-{n:02}' for n in [1,2,6,8,9,10,11,12,13,14,17,18,19,20,21]}
blocked=json.loads(subprocess.check_output([sys.executable,str(r/'scripts/gallery_index.py'),'--library','curated','--status','exclude','--json'],text=True))
assert len(blocked)==46
unknown=json.loads(subprocess.check_output([sys.executable,str(r/'scripts/gallery_index.py'),'--library','curated','--status','unreviewed','--json'],text=True))
assert {x['id'] for x in unknown}=={'template-107','template-108'}
print('PASS: exact user selection, public preview paths, 144 active / 15 Figma, blocked and unknown states remain distinct')
INNER
