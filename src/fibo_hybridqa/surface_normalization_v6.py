"""Configurable evidence-preserving output surface rules."""
import json
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]
DEFAULT_CONFIG=ROOT/'configs/surface_normalization_v1.json'


def load_config(path=DEFAULT_CONFIG):
    value=json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('version')!='surface-normalization-v1':raise ValueError('Unsupported surface config')
    ids=[row.get('id') for row in value.get('rules',[])]
    if len(ids)!=len(set(ids)) or any(not row.get('markers') for row in value.get('rules',[])):
        raise ValueError('Surface rules need unique IDs and nonempty markers')
    return value


def markers_for(field,class_id=None,path=DEFAULT_CONFIG):
    config=load_config(path);text=(str(field)+' '+str(class_id or '')).casefold();markers=set()
    for rule in config['rules']:
        if any(pattern in text for pattern in rule.get('field_patterns',[])) or any(
                pattern in text for pattern in rule.get('class_patterns',[])):
            markers.update(marker.casefold() for marker in rule['markers'])
    return markers or {marker.casefold() for marker in config.get('default_markers',[])}
