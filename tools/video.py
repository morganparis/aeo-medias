#!/usr/bin/env python3
"""Vidéos ElevenLabs par l'API officielle (POST /v1/flows/video), sans navigateur ni ordinateur connecté.
Sert d'abord aux présentateurs virtuels : une image du personnage + sa voix (mp3) → vidéo parlante (mp4).

Une demande = un fichier video/demandes/<id>.json poussé dans ce dépôt :
 {"create": {"model_id": "creatify-aurora-2", "image": "video/sources/cee/lea.jpg", "audio": "voix/sorties/<id>/00-cee_lea.mp3",
             "params": {"resolution": "720p"}, "name": "lea.mp4"},     image + voix → vidéo parlante
  {"create": {"model_id": "bytedance-seedance-v2.5", "prompt": "…", "images": ["…jpg"], "audios": ["…mp3"],
             "params": {"resolution": "1080p", "aspect_ratio": "9:16", "duration_secs": 10, "generate_audio": false}, "name": "x.mp4"}}
  ("create" accepte aussi une liste : une vidéo par plan, chacune avec son image et son extrait de voix)
  "images": [{"model_id": "gemini-3-pro-image", "prompt": "…", "aspect_ratio": "3:4", "params": {"resolution": "2K"},
              "refs": ["video/sources/cee/lea.jpg"], "name": "lea-a"}],   images générées ou retouchées (POST /v1/flows/image), faites avant les vidéos
  "fetch": [{"id": "<generation_id>", "name": "x.mp4"}],               récupère une génération déjà faite
  "list": true,                                                       liste les générations vidéo du compte (identifiants et états)
  "timeout": 1500}                                                    attente maximale en secondes
Sortie : video/sorties/<id>/<name> et meta.json (identifiant, état, octets, crédits dépensés, erreur éventuelle).
La clé vient du secret GitHub ELEVENLABS_API_KEY. Ni la clé ni les adresses signées ne sont jamais affichées."""
import base64, json, os, pathlib, time, urllib.error, urllib.request

API = 'https://api.elevenlabs.io/v1'
KEY = os.environ.get('ELEVENLABS_API_KEY')
ROOT = pathlib.Path(__file__).resolve().parent.parent
VD = ROOT / 'video'
MIME = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp', '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.mp4': 'video/mp4'}


class ApiError(Exception):
    def __init__(self, code, body): super().__init__(f'{code} {body[:600]!r}'); self.code = code


def call(path, data=None):
    req = urllib.request.Request(API + path, data=json.dumps(data).encode() if data is not None else None, method='POST' if data is not None else 'GET',
                                 headers={'xi-api-key': KEY, 'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=300) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read().decode('utf-8', 'replace'))


def credits():
    try: return call('/user/subscription').get('character_count')
    except ApiError: return None


def ref(path):
    p = ROOT / path
    return {'type': 'inline_base64', 'content_base64': base64.b64encode(p.read_bytes()).decode(), 'mime_type': MIME[p.suffix.lower()]}


def save(gen, dst):
    """Télécharge le média d'une génération terminée (adresse signée, jamais affichée)."""
    with urllib.request.urlopen(gen['content_url'], timeout=600) as r: data = r.read()
    dst.write_bytes(data); return len(data)


def wait(gid, timeout, kind='video'):
    t0, last, step = time.time(), None, 10 if kind == 'video' else 3
    while True:
        g = call(f'/flows/{kind}/' + gid)
        if g.get('status') != last: last = g.get('status'); print(f'{gid} : {last} après {time.time() - t0:.0f} s', flush=True)
        if last in ('completed', 'failed') or time.time() - t0 > timeout: return g
        time.sleep(step); step = min(step + (5 if kind == 'video' else 1), 30 if kind == 'video' else 8)


def main():
    if not KEY: raise SystemExit('Secret ELEVENLABS_API_KEY absent du dépôt.')
    todo = [p for p in sorted((VD / 'demandes').glob('*.json')) if not (VD / 'sorties' / p.stem / 'meta.json').exists()]
    only = os.environ.get('ONLY', '').split()
    if only: todo = [p for p in todo if str(p.relative_to(ROOT)) in only]
    for p in todo:
        req = json.loads(p.read_text()); out = VD / 'sorties' / p.stem; out.mkdir(parents=True, exist_ok=True)
        meta = {'demande': p.stem}; c0 = credits()
        try:
            if req.get('list'):
                r = call('/flows/video?page_size=50')
                meta['list'] = [{k: g.get(k) for k in ('id', 'status', 'content_mime_type', 'failure_reason', 'error_message') if g.get(k)} for g in r.get('generations', [])]
                meta['list_has_more'] = r.get('has_more')
            for im in req.get('images') or []:           # images d'abord : une image peut servir de référence aux suivantes et aux vidéos
                body = {'model_id': im['model_id'], 'prompt': im['prompt']}
                if im.get('aspect_ratio'): body['aspect_ratio'] = im['aspect_ratio']
                if im.get('refs'): body['images'] = [ref(r) for r in im['refs']]
                body.update(im.get('params') or {})
                gid = call('/flows/image', body)['id']; print('image créée :', gid, im['model_id'], flush=True)
                g = wait(gid, 300, 'image'); item = {'id': gid, 'model_id': im['model_id'], 'status': g.get('status')}
                if g.get('status') == 'completed':
                    ext = {'image/png': '.png', 'image/webp': '.webp'}.get(g.get('content_mime_type'), '.jpg')
                    dst = (out / im['name']).with_suffix(ext); item.update(file=dst.name, bytes=save(g, dst), mime=g.get('content_mime_type'))
                else: item.update({k: g.get(k) for k in ('failure_reason', 'error_message') if g.get(k)})
                meta.setdefault('images', []).append(item)
            jobs = [(f['id'], f['name'], {'id': f['id'], 'repris': True}) for f in req.get('fetch') or []]   # générations déjà lancées, à récupérer
            cs = req.get('create') or []
            for c in ([cs] if isinstance(cs, dict) else cs):
                if 'image' in c:   # portrait + voix (Creatify Aurora)
                    body = {'model_id': c['model_id'], 'image': ref(c['image']), 'audio': ref(c['audio'])}
                else:              # modèles à consigne (Seedance, Veo) : "prompt", listes "images" / "audios" / "videos", "start_frame"
                    body = {'model_id': c['model_id'], 'prompt': c['prompt']}
                    for k in ('images', 'audios', 'videos'):
                        if c.get(k): body[k] = [ref(x) for x in c[k]]
                    if c.get('start_frame'): body['start_frame'] = ref(c['start_frame'])
                body.update(c.get('params') or {})
                gid = call('/flows/video', body)['id']; print('génération créée :', gid, c['model_id'], c.get('params'), flush=True)
                jobs.append((gid, c['name'], {'id': gid, 'model_id': c['model_id'], 'params': c.get('params')}))
            t0, todo, step = time.time(), list(jobs), 10
            while todo:
                for job in list(todo):
                    gid, name, item = job; g = call('/flows/video/' + gid)
                    if g.get('status') != item.get('status'): item['status'] = g.get('status'); print(f"{gid} : {item['status']} après {time.time() - t0:.0f} s", flush=True)
                    if item['status'] == 'completed': item.update(file=name, bytes=save(g, out / name), mime=g.get('content_mime_type')); todo.remove(job)
                    elif item['status'] == 'failed': item.update({k: g.get(k) for k in ('failure_reason', 'error_message') if g.get(k)}); todo.remove(job)
                if not todo or time.time() - t0 > req.get('timeout', 1500): break
                time.sleep(step); step = min(step + 5, 30)
            if jobs: meta['videos'] = [j[2] for j in jobs]
        except ApiError as e:
            meta['error'] = str(e); print('erreur API :', e, flush=True)
        except Exception as e:  # réseau, fichier manquant… : on consigne et on passe à la demande suivante
            meta['error'] = f'{type(e).__name__}: {e}'[:600]; print('erreur :', meta['error'], flush=True)
        c1 = credits()
        if c0 is not None and c1 is not None: meta['credits'] = c1 - c0; meta['credits_total'] = c1
        try:
            sub = call('/user/subscription'); meta['formule'] = {k: sub.get(k) for k in ('tier', 'character_limit', 'next_character_count_reset_unix')}
        except ApiError: pass
        (out / 'meta.json').write_text(json.dumps(meta, indent=1, ensure_ascii=False)); print(p.stem, ':', {k: v for k, v in meta.items() if k != 'list'}, flush=True)


if __name__ == '__main__':
    main()
