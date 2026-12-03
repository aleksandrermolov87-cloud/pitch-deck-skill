"""Loopback transport for the two explicit, project-bound layout decisions."""
import base64
import html
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import subprocess
import tempfile
from urllib.parse import quote

WAITING = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Подготовка слайдов</title>
<style>body{max-width:680px;margin:12vh auto;padding:24px;font:18px/1.5 Arial,sans-serif;color:#242426}a{color:inherit}</style>
<h1>Выбор референсов сохранён</h1>
<p>Здесь появятся варианты слайдов, когда будет готов текст и собраны компоновки.</p>
<a href="references">Изменить выбор референсов</a><p role="status" id="notice"></p>
<script>
async function refresh(){
  try{
    const response=await fetch('state',{cache:'no-store'});
    if(!response.ok) throw new Error();
    const state=await response.json();
    if(state.phase!=='waiting'){location.replace('./');return}
    document.getElementById('notice').textContent='';
  }catch{document.getElementById('notice').textContent='Ожидаем подключения к локальному проекту…'}
  setTimeout(refresh,2000);
}
setTimeout(refresh,1000);
</script></html>"""


def serve(review, project, port, output, url_file=None):
    """Serve the project until interrupted and print the private session URL once."""
    project = Path(project).resolve()
    output = Path(output).absolute() if output else project / "out/deck.pptx"
    review.require(output.suffix.lower() == ".pptx", "The browser downloads a .pptx file")
    review.require(project.is_dir(), "Project directory does not exist")
    prefix = "/" + secrets.token_urlsafe(24) + "/"

    def file(name, exists=True):
        return review.safe_path(project, name, name, must_exist=exists)

    def config_paths():
        meta_path = file("deck.json", False)
        meta = review.read_json(meta_path)[0] if meta_path.exists() else {}
        config = meta.get("layoutReview", {})
        review.require(isinstance(config, dict), "layoutReview must be an object")
        manifest = file(config.get("manifest", "out/choice-site/manifest.json"), False)
        review.require(manifest.name == "manifest.json", "Expected a native manifest.json")
        decision = file(config.get("decision", "out/choice-site/choices.json"), False)
        return manifest, decision

    def current_selection(selection, offer, raw):
        ids = selection.get("referenceIds")
        options = {o["id"] for o in offer["options"]}
        return (selection.get("schemaVersion") == 1 and selection.get("choiceSource") == "user"
                and selection.get("offerHash") == review.sha256(raw) and isinstance(ids, list)
                and bool(ids) and all(isinstance(k, str) and k in options for k in ids)
                and len(set(ids)) == len(ids))

    def phase():
        offer, offered = review.read_json(file("data/reference-offer.json"))
        receipt = file("data/reference-choice.json", False)
        if not receipt.exists():
            return "references"
        try:
            selection, raw = review.read_json(receipt)
        except review.ReviewError:
            return "references"
        if not current_selection(selection, offer, offered):
            return "references"
        manifest, _ = config_paths()
        if manifest.is_file():
            board, _ = review.read_json(manifest)
            if board.get("schemaVersion") == 2 and board.get("referenceHash") == review.sha256(raw):
                source = file(board.get("contentFile"), False)
                if source.is_file() and review.sha256(source.read_bytes()) == board.get("contentHash"):
                    return "board"
        return "waiting"

    def references_page():
        offer, raw = review.read_json(file("data/reference-offer.json"))
        catalog = review.installed_sources()
        cards = []
        for option in offer["options"]:
            key = option["id"]
            original = (file(option["file"]) if "file" in option else
                        review.safe_path(review.SKILL_ROOT, catalog[key]["preview"], "original image"))
            data = original.read_bytes()
            review.require(review.sha256(data) == option["imageHash"], "The offered original has changed")
            uri = "data:" + review.image_mime(original, data) + ";base64," + base64.b64encode(data).decode()
            title, value = html.escape(option["title"], quote=True), html.escape(key, quote=True)
            cards.append(f'<label><img alt="{title}" src="{uri}"><input type="checkbox" value="{value}"> {title} ({value})</label>')
        template = (review.TEMPLATE_ROOT / "references.html").read_text(encoding="utf-8")
        return template.replace("__OFFER_HASH__", review.sha256(raw)).replace("__REFERENCE_CARDS__", "".join(cards))

    def board_page():
        manifest, _ = config_paths()
        board, _ = review.read_json(manifest)
        site = manifest.parent
        library, raw = review.read_json(review.safe_path(site, "library.json", "frozen library"))
        review.require(review.sha256(raw) == board["libraryHash"], "The frozen source library has changed")
        images = {}
        for unit in board["units"]:
            for variant in unit["variants"]:
                for asset, digest in (("originalImage", "originalHash"), ("previewImage", "previewImageHash")):
                    name = variant[asset]
                    if name not in images:
                        images[name] = review.safe_path(site, name, asset).read_bytes()
                    review.require(review.sha256(images[name]) == variant[digest], "A preview has changed")
        # Always use installed UI code. The project supplies data and native images.
        return review.packaged_page(board, library, images).decode("utf-8")

    def confirm_references(payload):
        with review.project_lock(project):
            offer, raw = review.read_json(file("data/reference-offer.json"))
            review.require(current_selection(payload, offer, raw),
                           "Выберите предложенные исходные страницы. Если предложение изменилось, обновите страницу.")
            receipt = file("data/reference-choice.json", False)
            selection = {key: payload[key] for key in ("schemaVersion", "choiceSource", "offerHash", "referenceIds")}
            previous = receipt.read_bytes() if receipt.exists() else None
            if previous is not None:
                try:
                    unchanged = json.loads(previous) == selection
                except (ValueError, UnicodeError):
                    unchanged = False
                if unchanged:
                    review.selected_sources(project)
                    return
            review.write_atomic(receipt, review.json_bytes(selection))
            try:
                review.selected_sources(project)
            except Exception:
                if previous is None:
                    receipt.unlink()
                else:
                    review.write_atomic(receipt, previous)
                raise

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # The startup line gives the operator the URL. Keep the token out of HTTP logs.

        def send(self, code, body, mime, headers=None):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, code, value):
            self.send(code, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def route(self, posting):
            authority = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get_all("Host") != [authority] or (posting and self.headers.get_all("Origin") != ["http://" + authority]):
                self.reply_json(403, {"error":"Недопустимый адрес запроса."})
                return
            paths = ("submit-references", "export") if posting else ("", "references", "state")
            if not self.path.startswith(prefix) or self.path[len(prefix):] not in paths:
                self.reply_json(404, {"error":"Страница не найдена."})
                return
            return self.path[len(prefix):]

        def do_GET(self):
            path = self.route(False)
            if path is None:
                return
            try:
                with review.project_lock(project):
                    stage = "references" if path == "references" else phase()
                    if path == "state":
                        page = None
                    elif stage == "board":
                        page = board_page()
                    elif stage == "references":
                        page = references_page()
                    else:
                        page = WAITING
                if page is None:
                    self.reply_json(200, {"phase":stage})
                else:
                    page = page.replace('<meta charset="utf-8">', '<meta charset="utf-8"><meta name="layout-review-live" content="1">', 1)
                    self.send(200, page.encode(), "text/html; charset=utf-8")
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                self.reply_json(409, {"error":str(exc)})

        def do_POST(self):
            path = self.route(True)
            if path is None:
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4 * 1024 * 1024 or self.headers.get_content_type() != "application/json":
                    self.reply_json(400, {"error":"Ожидалось решение в формате JSON."})
                    return
                payload = json.loads(self.rfile.read(length))
                review.require(isinstance(payload, dict), "Invalid decision object")
                if path == "submit-references":
                    confirm_references(payload)
                    self.reply_json(200, {"saved":True})
                    return
                manifest, decision = config_paths()
                with tempfile.TemporaryDirectory() as work:
                    candidate = Path(work) / "choices.json"
                    candidate.write_bytes(review.json_bytes(payload))
                    result = review.export(manifest.parent, candidate, project, output, save_decision_to=decision)
                data = output.read_bytes()
                review.require(review.sha256(data) == result["sha256"], "Презентация изменилась во время скачивания. Повторите выбор.")
                filename = quote(output.name, safe="")
                self.send(200, data, "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                          {"Content-Disposition":"attachment; filename*=UTF-8''" + filename, "X-Download-Name":filename})
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                self.reply_json(409, {"error":str(exc)})

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}{prefix}"
        if url_file:
            review.write_atomic(Path(url_file).absolute(), (url + "\n").encode())
        print(json.dumps({"url":url}), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
