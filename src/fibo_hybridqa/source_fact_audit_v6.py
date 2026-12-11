"""Deterministic source availability audit before any extraction enhancement."""
import re
import unicodedata


def normalized_text(value):
    return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',str(value))).strip().casefold()


def source_units(source):
    for cell in source.get('table',{}).get('cells',[]):
        text=cell.get('raw_text','')
        if text:yield {'source_id':cell['id'],'kind':'table','text':text}
    for paragraph in source.get('paragraphs',[]):
        text=paragraph.get('text','')
        if text:yield {'source_id':paragraph['id'],'kind':'paragraph','text':text}


def scan_terms(source,required_terms,related_terms=()):
    matches=[]
    for unit in source_units(source):
        text=normalized_text(unit['text'])
        for term in required_terms:
            needle=normalized_text(term)
            if needle and needle in text:
                matches.append({**unit,'term':term,'role':'required'})
        for term in related_terms:
            needle=normalized_text(term)
            if needle and needle in text:
                matches.append({**unit,'term':term,'role':'related'})
    return matches


def audit_source_availability(source,required_terms,related_terms=()):
    matches=scan_terms(source,required_terms,related_terms)
    required_hits=sorted({m['term'] for m in matches if m['role']=='required'})
    related_hits=sorted({m['term'] for m in matches if m['role']=='related'})
    missing_required=[term for term in required_terms if term not in required_hits]
    if required_hits and not missing_required:
        status='source_present'
        action='proceed_to_extraction_or_binding_verification'
    elif required_hits:
        status='incomplete_required_evidence'
        action='inspect_missing_required_terms_before_extraction_changes'
    elif related_hits:
        status='semantic_mismatch'
        action='retrieve_the_exact_required_fact_or_source; do not substitute related metrics'
    else:
        status='source_absent'
        action='retrieve_or_verify_the_source_document; numeric extraction cannot recover absent evidence'
    unique={}
    for match in matches:
        key=(match['source_id'],match['term'],match['role'])
        unique[key]=match
    return {'status':status,'recommended_action':action,
        'required_terms':list(required_terms),'related_terms':list(related_terms),
        'required_hits':required_hits,'related_hits':related_hits,
        'missing_required_terms':missing_required,'matches':list(unique.values()),
        'uses_gold':False,'model_calls':0}
