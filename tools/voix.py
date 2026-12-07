#!/usr/bin/env python3
"""Génère les voix ElevenLabs des demandes en attente (voix/demandes/*.json sans meta.json en sortie).

Demande : {"lines": [{"who": "ia"|"client", "t": "texte"}], "voices": {"ia": "<id>", "client": "<id>"} (facultatif)}
Sortie  : voix/sorties/<id>/NN-<who>.mp3 + meta.json {"lines": [{"file", "who", "dur"}], "voices": {...}}
Voix par défaut : français, accent parisien (bibliothèque partagée ElevenLabs), mémorisées dans voix/voix.json.
La clé vient du secret GitHub ELEVENLABS_API_KEY ; elle n'est jamais affichée."""
import json, os, pathlib, subprocess, urllib.error, urllib.parse, urllib.request

API = 'https://api.elevenlabs.io/v1'
KEY = os.environ.get('ELEVENLABS_API_KEY')
MODEL = os.environ.get('ELEVENLABS_MODEL', 'eleven_multilingual_v2')
ROOT = pathlib.Path(__file__).resolve().parent.parent
VX = ROOT / 'voix'


def call(path, data=None, raw=False):
    req = urllib.request.Request(API + path, data=json.dumps(data).encode() if data is not None else None,
                                 method='POST' if data is not None else 'GET',
                                 headers={'xi-api-key': KEY, 'Content-Type': 'application/json',
                                          'Accept': 'audio/mpeg' if raw else 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            b = r.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f'ElevenLabs {e.code} sur {path.split("?")[0]} : {e.read()[:300]!r}')
    return b if raw else json.loads(b)


def pick(gender, exclude=None):
    """Voix française (accent parisien si possible) la plus utilisée de la bibliothèque partagée, ajoutée au compte."""
    for accent in ('parisian', 'standard', ''):
        q = urllib.parse.urlencode({k: v for k, v in {'language': 'fr', 'gender': gender, 'accent': accent,
                                                         'page_size': 30, 'sort': 'usage_character_count_1y'}.items() if v})
        vs = [v for v in call('/shared-voices?' + q).get('voices', []) if v['voice_id'] != exclude]
        if vs:
            v = vs[0]
            try:
                call(f"/voices/add/{v['public_owner_id']}/{v['voice_id']}", {'new_name': f"FR {gender} {v['name']}"})
            except SystemExit as e:
                print('ajout de voix :', e)
            print('voix', gender, ':', v['name'], '|', v.get('accent'), '|', v['voice_id'])
            return v['voice_id']
    raise SystemExit('aucune voix française trouvée')


def main():
    if not KEY:
        raise SystemExit('Secret ELEVENLABS_API_KEY absent du dépôt.')
    vf = VX / 'voix.json'
    voices = json.loads(vf.read_text()) if vf.exists() else {}
    todo = [p for p in sorted((VX / 'demandes').glob('*.json')) if not (VX / 'sorties' / p.stem / 'meta.json').exists()]
    for p in todo:
        req = json.loads(p.read_text())
        v = dict(voices); v.update(req.get('voices') or {})
        if 'ia' not in v: v['ia'] = voices['ia'] = pick('female')
        if 'client' not in v: v['client'] = voices['client'] = pick('male', v['ia'])
        vf.write_text(json.dumps(voices, indent=1))
        out = VX / 'sorties' / p.stem; out.mkdir(parents=True, exist_ok=True)
        meta = []
        for i, ln in enumerate(req['lines']):
            f = out / f"{i:02d}-{ln['who']}.mp3"
            body = {'text': ln['t'].replace(' ', ' '), 'model_id': req.get('model', MODEL),
                    'voice_settings': {'stability': 0.45, 'similarity_boost': 0.8, 'style': 0.25, 'use_speaker_boost': True}}
            f.write_bytes(call(f"/text-to-speech/{v.get(ln['who'], v['ia'])}?output_format=mp3_44100_128", body, raw=True))
            d = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(f)],
                                     capture_output=True, text=True).stdout)
            meta.append({'file': f.name, 'who': ln['who'], 'dur': round(d, 3)})
        (out / 'meta.json').write_text(json.dumps({'lines': meta, 'voices': v}, indent=1))
        print(p.stem, ':', len(meta), 'répliques')


if __name__ == '__main__':
    main()
