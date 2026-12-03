"""Synthetic reference decisions for isolated tests only."""
import hashlib
import json


def select_reference(project, library, selected="template-001"):
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False))
    offer = project / "data/reference-offer.json"
    write(offer, {"schemaVersion": 1, "projectId": "test", "libraryFile": str(library.relative_to(project)),
                  "libraryHash": hashlib.sha256(library.read_bytes()).hexdigest(),
                  "options": [{"id": selected, "title": selected}]})
    decision = project / "data/reference-choice.json"
    write(decision, {"schemaVersion": 1, "choiceSource": "user", "referenceIds": [selected],
                     "offerHash": hashlib.sha256(offer.read_bytes()).hexdigest()})
    return hashlib.sha256(decision.read_bytes()).hexdigest()
