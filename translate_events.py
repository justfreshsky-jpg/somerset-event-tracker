"""Translate public event facts locally on the free standard Actions runner.

No hosted inference API, credentials, visitor requests, or private planner inputs.
Only exact source-text matches may reuse a cached translation.
"""
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
import time
import subprocess
import sys

MODEL = 'facebook/m2m100_418M'
REVISION = '55c2e61bbf05dfb8d7abccdc3fae6fc8512fd636'
LANGUAGES = ('tr', 'ar', 'ur')
FIELDS = ('title', 'note')
CACHE = Path('.cache/event-translations.json')
# Only benchmarked language pairs are enabled. Urdu candidates failed the check.
MARIAN = {
    'tr': ('Helsinki-NLP/opus-mt-tc-big-en-tr', 'e539fc16a8a1a0ea5950eb339b595bfcce990e90'),
    'ar': ('Helsinki-NLP/opus-mt-en-ar', '03087980e8ce753d64b3248ed0a912444545b840'),
}
TRANSLATION_SECONDS = 420
WORKER_SECONDS = 480


def key(text, language):
    return hashlib.sha256(('sentence-v3\0' + REVISION + '\0' + str(MARIAN.get(language)) + '\0' + language + '\0' + text).encode()).hexdigest()


def chunks(text):
    # Preserve all words; never silently truncate a long organizer note.
    result = []
    for sentence in re.split(r'(?<=[.!?;])\s+', text):
        current = ''
        for word in sentence.split():
            if len(word) > 400:
                raise ValueError('Unusually long token; retain original')
            if len(current) + len(word) + 1 > 400:
                result.append(current)
                current = ''
            current = (current + ' ' + word).strip()
        if current:
            result.append(current)
    return result


def faithful_facts(original, translated, language):
    def numbers(text):
        normalized = ''.join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
        return re.findall(r'\d+', normalized)
    if numbers(original) != numbers(translated):
        return False
    weekdays = {
        'Monday': ('pazartesi', 'الاثنين', 'پیر'),
        'Tuesday': ('salı', 'الثلاثاء', 'منگل'),
        'Wednesday': ('çarşamba', 'الأربعاء', 'بدھ'),
        'Thursday': ('perşembe', 'الخميس', 'جمعرات'),
        'Friday': ('cuma', 'الجمعة', 'جمعہ'),
        'Saturday': ('cumartesi', 'السبت', 'ہفتہ'),
        'Sunday': ('pazar', 'الأحد', 'اتوار'),
    }
    index = LANGUAGES.index(language)
    for day, words in weekdays.items():
        if re.search(r'\b' + day + r's?\b', original, re.I) and words[index] not in translated.lower():
            return False
    if any(token not in translated for token in re.findall(r'\b[A-Z]{2,}\b', original)):
        return False
    if language in ('ar', 'ur') and re.search(r'[A-Za-z]+(?: [A-Za-z]+){4}', translated):
        return False
    return True


def valid_translation(original, value, language, reviewed=False):
    if not isinstance(value, str) or not value.strip() or len(value) > 20000:
        return False
    # Arabic/Urdu must contain their script; Turkish must not silently become Arabic.
    arabic = any('\u0600' <= char <= '\u06ff' and unicodedata.category(char).startswith('L') for char in value)
    if (language in ('ar', 'ur') and not arabic) or (language == 'tr' and arabic):
        return False
    if re.findall(r'https?://[^\s<>]+', original) != re.findall(r'https?://[^\s<>]+', value):
        return False
    # Version-controlled reviewed phrases intentionally translate GYM/RSVP and
    # written-out numerals. Cached or generated text never inherits that trust.
    if reviewed:
        return True
    if value.strip().casefold() == original.strip().casefold():
        return False
    if re.search(r'\bcancell?ed\b|\bcancellation\b', original, re.I):
        words = {'tr': r'iptal', 'ar': r'إلغاء|ملغ[ىي]|ألغي', 'ur': r'منسوخ'}
        if not re.search(words[language], value, re.I):
            return False
    return faithful_facts(original, value, language)


def translator_chain(load, deadline):
    loaded, unavailable = {}, set()
    def translate(text, language):
        names = [('m2m100', None)] + ([('marian-' + language, language)] if language in MARIAN else [])
        for name, pair in names:
            if time.monotonic() >= deadline or name in unavailable:
                continue
            if name not in loaded:
                try:
                    loaded[name] = load(pair)
                except Exception:
                    unavailable.add(name)
                    continue
            try:
                value = loaded[name](text, language)
                if valid_translation(text, value, language):
                    return value
            except Exception:
                unavailable.add(name)
                continue
        raise ValueError('No valid translation within the public-text budget')
    return translate


def translate_catalog(catalog, cache, translate, deadline=None, reviewed=None):
    reviewed = reviewed or {}
    active = {}
    complete = {lang: 0 for lang in LANGUAGES}
    for event in catalog['events']:
        event.pop('translations', None)
        translated = {}
        for lang in LANGUAGES:
            fields = {}
            for field in FIELDS:
                original = event.get(field, '')
                if not original:
                    continue
                ident = key(original, lang)
                value = reviewed.get(original, {}).get(lang)
                if not valid_translation(original, value, lang, reviewed=True):
                    value = cache.get(ident)
                    if not valid_translation(original, value, lang):
                        value = None
                if value is None:
                    if deadline is None or time.monotonic() < deadline:
                        try:
                            value = ' '.join(translate(part, lang) for part in chunks(original)).strip()
                            if not valid_translation(original, value, lang):
                                value = None
                        except Exception:
                            # Translation outages must not stop fresh event publication.
                            value = None
                    if value:
                        cache[ident] = value
                if value:
                    active[ident] = value
                    fields[field] = value
            if fields:
                translated[lang] = fields
            if all(field in fields for field in FIELDS if event.get(field)):
                complete[lang] += 1
        if translated:
            event['translations'] = translated
    catalog['translation'] = {'method': 'automatic', 'model': MODEL,
        'revision': REVISION, 'fallback_models': {lang: pair[0] for lang, pair in MARIAN.items()}, 'total': len(catalog['events']), 'complete': complete}
    return active


def model_translator(pair=None):
    import torch
    from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer, MarianMTModel, MarianTokenizer
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    if pair:
        name, revision = MARIAN[pair]
        tokenizer = MarianTokenizer.from_pretrained(name, revision=revision)
        model = MarianMTModel.from_pretrained(name, revision=revision).eval()
    else:
        tokenizer = M2M100Tokenizer.from_pretrained(MODEL, revision=REVISION, src_lang='en')
        model = M2M100ForConditionalGeneration.from_pretrained(MODEL, revision=REVISION).eval()

    def translate(text, language):
        inputs = tokenizer(('>>ara<< ' if pair == 'ar' else '') + text, return_tensors='pt')
        if inputs['input_ids'].shape[1] > 480:
            raise ValueError('Retain original rather than truncate input')
        with torch.inference_mode():
            options = {} if pair else {'forced_bos_token_id': tokenizer.get_lang_id(language)}
            output = model.generate(**inputs, **options, num_beams=3, max_new_tokens=256)
        if output[0, -1].item() != tokenizer.eos_token_id:
            raise ValueError('Incomplete translation')
        return tokenizer.batch_decode(output, skip_special_tokens=True)[0]
    return translate


def worker(offline=False):
    catalog_path = Path('site/events.json')
    catalog = json.loads(catalog_path.read_text())
    try:
        cache = json.loads(CACHE.read_text())
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    deadline = time.monotonic() + (0 if offline else TRANSLATION_SECONDS)
    translate = translator_chain(model_translator, deadline)
    reviewed = json.loads(Path('data/event-translations.json').read_text())
    active = translate_catalog(catalog, cache, translate, deadline, reviewed)
    CACHE.parent.mkdir(exist_ok=True)
    cache_temp = CACHE.with_suffix('.tmp')
    cache_temp.write_text(json.dumps(active, ensure_ascii=False))
    cache_temp.replace(CACHE)
    temporary = catalog_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(catalog_path)
    print(json.dumps(catalog['translation']))
    if any(n != len(catalog['events']) for n in catalog['translation']['complete'].values()):
        print('::warning::Some translations unavailable; original text remains visible and will be retried next run.')


def main():
    # A hard process deadline also bounds model downloads and stuck inference.
    # Valid cached/reviewed text can still publish when the model worker fails.
    try:
        subprocess.run([sys.executable, __file__, '--worker'], timeout=WORKER_SECONDS, check=True)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        print('::warning::Translation worker unavailable; retaining reviewed/cache/original text.')
        worker(offline=True)


if __name__ == '__main__':
    worker() if '--worker' in sys.argv else main()
