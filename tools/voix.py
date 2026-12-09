#!/usr/bin/env python3
"""Génère les voix ElevenLabs des demandes en attente (voix/demandes/*.json sans meta.json en sortie).

Demande : {"lines": [{"who": "ia"|"client"|"voix_off", "t": "texte à dire"}],
           "model": "eleven_v3" (défaut), "voices": {...} (facultatif), "voice_settings": {...} (facultatif)}
Le texte arrive déjà « oralisé » (heures, sigles et nombres écrits en toutes lettres) et peut porter des
balises d'expression eleven_v3 en tête ([excited], [warmly], [worried]…).
Sortie  : voix/sorties/<id>/NN-<who>.mp3 + meta.json {"lines": [{"file", "who", "dur"}], "voices": {...}, "model"}
Voix (mémorisées dans voix/voix.json) : françaises, accent parisien, choisies dans la bibliothèque partagée
par usage (conversationnel pour l'agent et le client, réseaux sociaux / publicité pour la voix off).
La clé vient du secret GitHub ELEVENLABS_API_KEY ; elle n'est jamais affichée."""
import json, os, pathlib, subprocess, urllib.error, urllib.parse, urllib.request

API = 'https://api.elevenlabs.io/v1'
KEY = os.environ.get('ELEVENLABS_API_KEY')
MODEL = os.environ.get('ELEVENLABS_MODEL', 'eleven_v3')
ROOT = pathlib.Path(__file__).resolve().parent.parent
VX = ROOT / 'voix'
NBSP = chr(160)
ROLES = {'ia': ('female', ['conversational', 'social_media']),
         'client': ('male', ['conversational', 'characters_animation']),
         'voix_off': ('male', ['social_media', 'advertisement', 'narrative_story']),
         # cee.fr : voix candidates du présentateur permanent (essais du 9 décembre 2026)
         'cee_claire': ('female', ['informative_educational', 'narrative_story', 'social_media'], 'middle_aged'),
         'cee_julien': ('male', ['informative_educational', 'narrative_story', 'conversational'], 'middle_aged'),
         'cee_lea': ('female', ['social_media', 'conversational'], 'young')}


class ApiError(Exception):
    def __init__(self, code, body): super().__init__(f'{code} {body[:300]!r}'); self.code = code


def call(path, data=None, raw=False):
    req = urllib.request.Request(API + path, data=json.dumps(data).encode() if data is not None else None,
                                 method='POST' if data is not None else 'GET',
                                 headers={'xi-api-key': KEY, 'Content-Type': 'application/json',
                                          'Accept': 'audio/mpeg' if raw else 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            b = r.read()
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read())
    return b if raw else json.loads(b)


def pick(role, exclude=()):
    """Voix française, accent parisien si possible, la plus utilisée pour l'usage voulu ; ajoutée au compte."""
    gender, uses, *rest = ROLES[role]
    for age in ([rest[0], ''] if rest else ['']):  # tranche d'âge voulue d'abord, puis sans
      for accent in ('parisian', 'standard', ''):
        for use in uses + ['']:
            q = urllib.parse.urlencode({k: v for k, v in {'language': 'fr', 'gender': gender, 'age': age, 'accent': accent, 'use_cases': use,
                                                             'page_size': 30, 'sort': 'usage_character_count_1y'}.items() if v})
            try:
                vs = [v for v in call('/shared-voices?' + q).get('voices', []) if v['voice_id'] not in exclude]
            except ApiError as e:
                print('recherche de voix :', e); vs = []
            if age: vs = [v for v in vs if v.get('age') in (age, None, '')]
            if vs:
                v = vs[0]
                try:
                    call(f"/voices/add/{v['public_owner_id']}/{v['voice_id']}", {'new_name': f"FR {role} {v['name']}"})
                except ApiError as e:
                    print('ajout de voix :', e)
                print('voix', role, ':', v['name'], '|', v.get('accent'), '|', v.get('age'), '|', v.get('use_case'), '|', v['voice_id'])
                inf = VX / 'voix-infos.json'
                infos = json.loads(inf.read_text()) if inf.exists() else {}
                infos[role] = {k: v.get(k) for k in ('name', 'gender', 'age', 'accent', 'use_case', 'descriptive', 'description', 'voice_id')}
                inf.write_text(json.dumps(infos, indent=1, ensure_ascii=False))
                return v['voice_id']
    raise SystemExit('aucune voix française trouvée pour ' + role)


def tts(voice, text, model, vs, ctx):
    """Synthèse avec repli : si l'API refuse un paramètre facultatif, on réessaie sans lui."""
    body = {'text': text, 'model_id': model, 'voice_settings': vs, 'language_code': 'fr', 'apply_text_normalization': 'on'}
    if not model.startswith('eleven_v3'): body.update(ctx)
    opt = ['previous_text', 'next_text', 'apply_text_normalization', 'language_code']
    while True:
        try:
            return call(f'/text-to-speech/{voice}?output_format=mp3_44100_128', body, raw=True)
        except ApiError as e:
            left = [k for k in opt if k in body]
            if e.code in (400, 422) and left:
                print('repli sans', left[0], ':', e); body.pop(left[0]); continue
            if e.code in (400, 422) and 'speed' in body['voice_settings']:
                body['voice_settings'] = {k: v for k, v in body['voice_settings'].items() if k != 'speed'}; continue
            raise SystemExit(f'ElevenLabs {e}')


def main():
    if not KEY:
        raise SystemExit('Secret ELEVENLABS_API_KEY absent du dépôt.')
    try:
        sub = call('/user/subscription')
        used, lim = sub.get('character_count', 0), sub.get('character_limit', 0)
        print(f"abonnement ElevenLabs : {sub.get('tier')} | crédits utilisés {used} / {lim} | renouvellement {sub.get('next_character_count_reset_unix')}")
    except ApiError as e:
        print('abonnement illisible :', e)
    vf = VX / 'voix.json'
    voices = json.loads(vf.read_text()) if vf.exists() else {}
    todo = [p for p in sorted((VX / 'demandes').glob('*.json')) if not (VX / 'sorties' / p.stem / 'meta.json').exists()]
    for p in todo:
        req = json.loads(p.read_text()); model = req.get('model', MODEL)
        for role in sorted({ln['who'] for ln in req['lines']} | {'ia'}):
            if role in ROLES and role not in voices:
                voices[role] = pick(role, exclude=set(voices.values()))
        vf.write_text(json.dumps(voices, indent=1))
        v = dict(voices); v.update(req.get('voices') or {})
        out = VX / 'sorties' / p.stem; out.mkdir(parents=True, exist_ok=True)
        meta = []
        for i, ln in enumerate(req['lines']):
            f = out / f"{i:02d}-{ln['who']}.mp3"
            if model.startswith('eleven_v3'):
                vs = {'stability': 0.5, 'similarity_boost': 0.8, 'use_speaker_boost': True}
            else:
                vs = {'stability': 0.32, 'similarity_boost': 0.85, 'style': 0.5, 'use_speaker_boost': True, 'speed': 1.07}
            vs.update(req.get('voice_settings') or {}); vs.update(ln.get('voice_settings') or {})
            ctx = {}
            if i > 0: ctx['previous_text'] = req['lines'][i - 1]['t'].replace(NBSP, ' ')
            if i + 1 < len(req['lines']): ctx['next_text'] = req['lines'][i + 1]['t'].replace(NBSP, ' ')
            f.write_bytes(tts(v.get(ln['who'], v['ia']), ln['t'].replace(NBSP, ' '), model, vs, ctx))
            d = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(f)],
                                     capture_output=True, text=True).stdout)
            meta.append({'file': f.name, 'who': ln['who'], 'dur': round(d, 3)})
        (out / 'meta.json').write_text(json.dumps({'lines': meta, 'voices': v, 'model': model}, indent=1))
        print(p.stem, ':', len(meta), 'répliques,', model)


if __name__ == '__main__':
    main()
