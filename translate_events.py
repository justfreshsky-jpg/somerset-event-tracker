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

MODEL = 'facebook/m2m100_418M'
REVISION = '55c2e61bbf05dfb8d7abccdc3fae6fc8512fd636'
LANGUAGES = ('tr', 'ar', 'ur')
FIELDS = ('title', 'note')
CACHE = Path('.cache/event-translations.json')


def key(text, language):
    return hashlib.sha256(('sentence-v2\0' + REVISION + '\0' + language + '\0' + text).encode()).hexdigest()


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
                value = reviewed.get(original, {}).get(lang) or cache.get(ident)
                if not isinstance(value, str) or not value.strip():
                    value = None
                    if deadline is None or time.monotonic() < deadline:
                        try:
                            value = ' '.join(translate(part, lang) for part in chunks(original)).strip()
                            if not value or len(value) > 20000 or not faithful_facts(original, value, lang):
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
        'revision': REVISION, 'total': len(catalog['events']), 'complete': complete}
    return active


def model_translator():
    import torch
    from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    tokenizer = M2M100Tokenizer.from_pretrained(MODEL, revision=REVISION, src_lang='en')
    model = M2M100ForConditionalGeneration.from_pretrained(MODEL, revision=REVISION).eval()

    def translate(text, language):
        inputs = tokenizer(text, return_tensors='pt')
        if inputs['input_ids'].shape[1] > 480:
            raise ValueError('Retain original rather than truncate input')
        with torch.inference_mode():
            output = model.generate(**inputs, forced_bos_token_id=tokenizer.get_lang_id(language),
                                    num_beams=3, max_new_tokens=256)
        if output[0, -1].item() != tokenizer.eos_token_id:
            raise ValueError('Incomplete translation')
        return tokenizer.batch_decode(output, skip_special_tokens=True)[0]
    return translate


def main():
    catalog_path = Path('site/events.json')
    catalog = json.loads(catalog_path.read_text())
    try:
        cache = json.loads(CACHE.read_text())
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    # Load lazily so unchanged catalogs need no model download or inference.
    translator = None
    unavailable = False
    def translate(text, language):
        nonlocal translator, unavailable
        if unavailable:
            raise RuntimeError('Translation unavailable')
        if translator is None:
            try:
                translator = model_translator()
            except Exception:
                unavailable = True
                raise
        return translator(text, language)
    reviewed = json.loads(Path('data/event-translations.json').read_text())
    active = translate_catalog(catalog, cache, translate, time.monotonic() + 720, reviewed)
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(active, ensure_ascii=False))
    temporary = catalog_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(catalog_path)
    print(json.dumps(catalog['translation']))
    if any(n != len(catalog['events']) for n in catalog['translation']['complete'].values()):
        print('::warning::Some translations unavailable; original text remains visible and will be retried next run.')


if __name__ == '__main__':
    main()
