#!/usr/bin/env python3
"""Génère les voix ElevenLabs des demandes en attente (voix/demandes/*.json sans meta.json en sortie).

Demande : {"lines": [{"who": "ia"|"client"|"voix_off", "t": "texte à dire", "model": ... (facultatif)}],
           "model": "eleven_v3" (défaut) ou "eleven_v4", "voices": {rôle: voice_id} (facultatif), "voice_settings": {...} (facultatif),
           "add": [{"public_owner_id", "voice_id", "name"}] (voix de la bibliothèque à ajouter au compte, facultatif),
           "timestamps": true (écrit aussi NN-<who>.json : horodatage de chaque caractère, facultatif),
           "catalogue": [{paramètres de /shared-voices}] (liste les voix candidates dans catalogue.json, sans crédit, facultatif)}
Le texte arrive déjà « oralisé » (heures, sigles et nombres écrits en toutes lettres) et peut porter des
balises d'expression eleven_v3 en tête ([excited], [warmly], [worried]…).
Sortie  : voix/sorties/<id>/NN-<who>.mp3 + meta.json {"lines": [{"file", "who", "dur"}], "voices": {...}, "model"}
Voix (mémorisées dans voix/voix.json) : françaises, accent parisien, choisies dans la bibliothèque partagée
par usage (conversationnel pour l'agent et le client, réseaux sociaux / publicité pour la voix off).
La clé vient du secret GitHub ELEVENLABS_API_KEY ; elle n'est jamais affichée."""
import base64, json, os, pathlib, subprocess, urllib.error, urllib.parse, urllib.request

API = 'https://api.elevenlabs.io/v1'
KEY = os.environ.get('ELEVENLABS_API_KEY')
MODEL = os.environ.get('ELEVENLABS_MODEL', 'eleven_v3')
ROOT = pathlib.Path(__file__).resolve().parent.parent
VX = ROOT / 'voix'
NBSP = chr(160)
ROLES = {'ia': ('female', ['conversational', 'social_media']),
         'client': ('male', ['conversational', 'characters_animation']),
         'voix_off': ('male', ['social_media', 'advertisement', 'narrative_story']),
         # cee.fr : duo de présentateurs choisi par Morgan le 9 décembre 2026 (voix fixées dans voix/voix.json, modèle eleven_v4)
         'cee_lea': ('female', ['social_media', 'conversational'], 'young'),
         'cee_julien': ('male', ['conversational', 'narrative_story'], 'middle_aged')}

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


def new_gen(model):
    """Modèles pilotés par balises (v3, v4) : pas de texte de contexte, pas de style ni de vitesse."""
    return model.startswith(('eleven_v3', 'eleven_v4'))


def settings(model):
    if model.startswith('eleven_v4'): return {'stability': 0.5, 'similarity_boost': 0.75}
    if model.startswith('eleven_v3'): return {'stability': 0.5, 'similarity_boost': 0.8, 'use_speaker_boost': True}
    return {'stability': 0.32, 'similarity_boost': 0.85, 'style': 0.5, 'use_speaker_boost': True, 'speed': 1.07}


def tts(voice, text, model, vs, ctx):
    """Synthèse avec repli : si l'API refuse un paramètre facultatif, on réessaie sans lui."""
    body = {'text': text, 'model_id': model, 'voice_settings': dict(vs), 'language_code': 'fr', 'apply_text_normalization': 'on'}
    if not new_gen(model): body.update(ctx)
    opt = ['previous_text', 'next_text', 'apply_text_normalization', 'language_code']
    while True:
        try:
            return call(f'/text-to-speech/{voice}?output_format=mp3_44100_128', body, raw=True)
        except ApiError as e:
            if e.code not in (400, 422): raise
            left = [k for k in opt if k in body]
            st = body.get('voice_settings')
            if left:
                print('repli sans', left[0], ':', e); body.pop(left[0])
            elif st and 'speed' in st:
                body['voice_settings'] = {k: v for k, v in st.items() if k != 'speed'}
            elif st and set(st) - {'stability', 'similarity_boost'}:
                print('repli réglages réduits :', e); body['voice_settings'] = {k: v for k, v in st.items() if k in ('stability', 'similarity_boost')}
            elif st:
                print('repli sans réglages :', e); body.pop('voice_settings')
            else:
                raise


def tts_ts(voice, text, model, vs):
    """Synthèse avec l'horodatage de chaque caractère (pour des sous-titres calés au mot près)."""
    body = {'text': text, 'model_id': model, 'voice_settings': dict(vs), 'language_code': 'fr', 'apply_text_normalization': 'on'}
    r = call(f'/text-to-speech/{voice}/with-timestamps?output_format=mp3_44100_128', body)
    return base64.b64decode(r['audio_base64']), {'alignment': r.get('alignment'), 'normalized_alignment': r.get('normalized_alignment')}


CAT = ('voice_id', 'public_owner_id', 'name', 'gender', 'age', 'accent', 'language', 'locale', 'category', 'use_case', 'descriptive',
       'description', 'usage_character_count_1y', 'usage_character_count_7d', 'cloned_by_count', 'featured', 'notice_period', 'rate',
       'fiat_rate', 'free_users_allowed', 'live_moderation_enabled', 'date_unix')


def catalogue(queries, out):
    """Liste des voix de la bibliothèque partagée pour plusieurs recherches (aucun crédit dépensé) → catalogue.json."""
    seen = {}
    for q in queries:
        params = urllib.parse.urlencode({k: v for k, v in q.items() if v not in ('', None)}, doseq=True)
        try:
            vs = call('/shared-voices?' + params).get('voices', [])
        except ApiError as e:
            print('catalogue :', params, e); continue
        print('catalogue :', params, '→', len(vs))
        for v in vs:
            d = seen.setdefault(v['voice_id'], {k: v.get(k) for k in CAT})
            d['modeles_fr'] = sorted({x.get('model_id') for x in v.get('verified_languages') or [] if x.get('language') == 'fr'
                                      and x.get('model_id') in ('eleven_v4', 'eleven_v3', 'eleven_multilingual_v2')})
            d.setdefault('tri', []).append(q.get('sort', ''))
    rows = sorted(seen.values(), key=lambda d: -(d.get('usage_character_count_1y') or 0))
    (out / 'catalogue.json').write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    return len(rows)


def add_shared(items):
    """Ajoute au compte des voix de la bibliothèque partagée choisies à la main (sinon la synthèse est refusée)."""
    for a in items:
        try:
            call(f"/voices/add/{a['public_owner_id']}/{a['voice_id']}", {'new_name': a.get('name') or a['voice_id']})
            print('voix ajoutée :', a.get('name'), a['voice_id'])
        except ApiError as e:
            print('ajout de voix :', a.get('name'), e)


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
        req = json.loads(p.read_text()); model = req.get('model', MODEL); lines = req.get('lines') or []
        out = VX / 'sorties' / p.stem; out.mkdir(parents=True, exist_ok=True)
        ncat = catalogue(req['catalogue'], out) if req.get('catalogue') else None
        if req.get('add'): add_shared(req['add'])
        for role in sorted({ln['who'] for ln in lines} | {'ia'}):
            if role in ROLES and role not in voices:
                voices[role] = pick(role, exclude=set(voices.values()))
        vf.write_text(json.dumps(voices, indent=1))
        v = dict(voices); v.update(req.get('voices') or {})
        meta = []
        for i, ln in enumerate(lines):
            f = out / f"{i:02d}-{ln['who']}.mp3"
            m = ln.get('model', model)
            vs = settings(m); vs.update(req.get('voice_settings') or {}); vs.update(ln.get('voice_settings') or {})
            ctx = {}
            if i > 0: ctx['previous_text'] = lines[i - 1]['t'].replace(NBSP, ' ')
            if i + 1 < len(lines): ctx['next_text'] = lines[i + 1]['t'].replace(NBSP, ' ')
            voice, text = v.get(ln['who'], v['ia']), ln['t'].replace(NBSP, ' ')
            try:
                if req.get('timestamps') or ln.get('timestamps'):
                    try:
                        audio, al = tts_ts(voice, text, m, vs)
                        f.with_suffix('.json').write_text(json.dumps(al, ensure_ascii=False))
                    except (ApiError, KeyError) as e:
                        print('horodatage refusé, synthèse simple :', e); audio = tts(voice, text, m, vs, ctx)
                else:
                    audio = tts(voice, text, m, vs, ctx)
            except ApiError as e:
                if m == MODEL: raise SystemExit(f'ElevenLabs {e}')
                print('modèle', m, 'refusé, repli sur', MODEL, ':', e)  # un essai de modèle ne doit jamais bloquer la production
                m = MODEL
                try:
                    audio = tts(voice, text, m, settings(m), ctx)
                except ApiError as e2:
                    raise SystemExit(f'ElevenLabs {e2}')
            f.write_bytes(audio)
            try:
                d = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(f)],
                                         capture_output=True, text=True).stdout)
            except (OSError, ValueError):
                d = len(audio) * 8 / 128000  # sans ffprobe : mp3 à débit constant de 128 kbit/s
            meta.append({'file': f.name, 'who': ln['who'], 'dur': round(d, 3), 'model': m})
        info = {'lines': meta, 'voices': v, 'model': model}
        if ncat is not None: info['catalogue'] = ncat
        (out / 'meta.json').write_text(json.dumps(info, indent=1))
        print(p.stem, ':', len(meta), 'répliques,', model, '' if ncat is None else f'| catalogue {ncat} voix')


if __name__ == '__main__':
    main()
