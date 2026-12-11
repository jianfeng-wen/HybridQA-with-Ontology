"""Chunked source-to-graph extraction with deterministic merge."""
from pathlib import Path

from . import sequential_schema_v4 as s
from .chunk_audit_v7 import audit_chunked_graph
from .entity_pair_verifier_v7 import PairwiseLLMVerifier
from .graph_bindings_v4 import binding_issues
from .graph_merge_v7 import (
    materialize_primary_key_labels,
    materialize_unique_country_from_evidence,
    merge_chunk_graphs,
)
from .source_chunk_v7 import chunk_coverage, plan_source_chunks
from .source_units_hybridqa_v6 import (
    CompactGraph,
    build_units,
    expand_graph,
)
from .source_units_hybridqa_v5 import unit_inputs


def _size(client, name, default, minimum=1):
    value = int(client.env.get(name, default))
    if value < minimum:
        raise ValueError(name + " must be >= " + str(minimum))
    return value


def _pairwise_config(client):
    mode = str(client.env.get("ENTITY_PAIRWISE_MODE", "off")).strip().lower()
    enabled = mode not in ("off", "disabled", "0", "false", "none")
    threshold = float(client.env.get("ENTITY_PAIRWISE_THRESHOLD", "0.85"))
    maximum = int(client.env.get("ENTITY_PAIRWISE_MAX_CANDIDATES", "16"))
    max_tokens = int(client.env.get("ENTITY_PAIRWISE_MAX_TOKENS", "1200"))
    if not 0 <= threshold <= 1:
        raise ValueError("ENTITY_PAIRWISE_THRESHOLD must be in [0, 1]")
    if maximum < 0:
        raise ValueError("ENTITY_PAIRWISE_MAX_CANDIDATES must be >= 0")
    if not 1 <= max_tokens <= 6000:
        raise ValueError("ENTITY_PAIRWISE_MAX_TOKENS must be between 1 and 6000")
    return {
        "enabled": enabled and maximum > 0,
        "threshold": threshold,
        "max_candidates": maximum,
        "max_tokens": max_tokens,
    }


def build_chunked_graph(client,prompt,source,schema,cache):
    root=Path(__file__).resolve().parents[2]
    chunk_prompt=(root/'prompts/function_pipeline_hybridqa_v7/build_chunk.md').read_text(
        encoding='utf-8'
    )
    rows=_size(client,'BUILD_CHUNK_ROWS',3)
    max_chars=_size(client,'BUILD_CHUNK_MAX_CHARS',8000,500)
    passage_chars=_size(client,'BUILD_PASSAGE_MAX_CHARS',6000,500)
    overlap=_size(client,'BUILD_CHUNK_OVERLAP',256,0)
    if overlap >= passage_chars:
        raise ValueError("BUILD_CHUNK_OVERLAP must be smaller than BUILD_PASSAGE_MAX_CHARS")
    pairwise=_pairwise_config(client)

    context,unit_key=build_units(client,source,cache)
    cells={cell['alias']:cell for cell in unit_inputs(source)}
    source_bindings={
        cells[alias]['id']:binding['unit_id']
        for binding in context['bindings']
        for alias in binding['cell_aliases']
    }
    chunks=plan_source_chunks(
        source, rows_per_chunk=rows, max_chars=max_chars,
        passage_max_chars=passage_chars, overlap=overlap,
    )
    coverage=chunk_coverage(source,chunks)
    if not coverage['complete']:
        raise ValueError('Chunk planning lost source units: '+repr(coverage))

    graphs=[]; keys=[]
    for chunk in chunks:
        current,key=s.invoke(
            client,
            chunk_prompt,
            {
                **chunk['source'],
                'chunk_metadata': {
                    'chunk_id': chunk['chunk_id'],
                    'kind': chunk['kind'],
                    'window': chunk['window'],
                    'char_count': chunk['char_count'],
                },
                'schema': schema,
                'source_units': context['units'],
                'source_cell_unit_bindings': source_bindings,
            },
            CompactGraph,
            lambda value, chunk_source=chunk['source']: expand_graph(
                value, chunk_source, schema, context, source_bindings,
                strict_predicate_kind=True,
            ),
            cache,
        )
        graphs.append(current)
        keys.append(key)

    verifier=None
    pair_prompt=""
    if pairwise["enabled"] and pairwise["max_candidates"] > 0:
        pair_prompt=(root/'prompts/function_pipeline_hybridqa_v7/entity_pair_verifier.md').read_text(
            encoding='utf-8'
        )
        verifier=PairwiseLLMVerifier(
            client,cache,pair_prompt,
            min_confidence=pairwise["threshold"],
            max_output_tokens=pairwise["max_tokens"],
        )
    graph,ledger=merge_chunk_graphs(
        graphs,[chunk['chunk_id'] for chunk in chunks],source=source,schema=schema,
        verifier=verifier,max_verifications=pairwise["max_candidates"],
    )
    if verifier is not None:
        graph['entity_resolution']['verifier_receipts']=verifier.receipts
    ledger=materialize_primary_key_labels(graph,schema,source,ledger)
    ledger=materialize_unique_country_from_evidence(graph,schema,source,ledger)
    chunk_audit=audit_chunked_graph(source,chunks,graphs,graph,ledger,keys)
    graph['merge_ledger']=ledger
    graph['chunk_audit']=chunk_audit
    if chunk_audit['hard_failures']:
        raise ValueError(
            'Chunk provenance audit failed: '+repr(chunk_audit['hard_failures'])
        )
    graph['binding_issues']=binding_issues(schema,graph)
    cited={
        evidence['source_id']
        for kind in ('entities','object_facts','data_facts')
        for item in graph[kind]
        for evidence in item.get('evidence',[])
    }
    graph['build_request_keys']=keys
    graph['chunking']={
        'version':'v7',
        'chunks':[
            {
                'chunk_id':chunk['chunk_id'],
                'kind':chunk['kind'],
                'char_count':chunk['char_count'],
                'window':chunk['window'],
                'request_key':key,
            }
            for chunk,key in zip(chunks,keys)
        ],
        'coverage':coverage,
        'audit_status':chunk_audit['status'],
        'coverage_complete':chunk_audit['coverage_complete'],
        'merge_ledger_sha256':s.digest(ledger),
        'entity_pairwise':{
            **pairwise,
            'prompt_sha256':s.digest(pair_prompt) if pair_prompt else None,
        },
    }
    graph['construction_quality']={
        'schema_expressivity_observations':graph.get('issues',[]),
        'build_fidelity':{
            'entity_count':len(graph['entities']),
            'object_fact_count':len(graph['object_facts']),
            'data_fact_count':len(graph['data_facts']),
            'cited_source_count':len(cited),
            'quarantined_count':len(graph.get('quarantined',[])),
            'binding_issues':graph['binding_issues'],
            'chunk_count':len(chunks),
            'merge_conflict_count':len(ledger['conflicts']),
            'chunk_audit_status':chunk_audit['status'],
            'unmapped_row_count':len(chunk_audit['unmapped_rows']),
            'unmapped_passage_count':len(chunk_audit['unmapped_passages']),
            'entity_pairwise_verified':(
                graph.get('entity_resolution',{}).get('stats',{}).get('pairwise_verified',0)
            ),
        },
        'interpretation':'Chunk coverage and merge provenance are mechanical diagnostics, not semantic completeness.',
    }
    key=s.digest({
        'unit_key':unit_key,
        'chunk_keys':keys,
        'chunk_manifest':graph['chunking'],
        'prompt_sha256':s.digest(chunk_prompt),
        'entity_resolution_sha256':s.digest(graph.get('entity_resolution',{})),
    })
    return graph,key,{
        'request_key':unit_key,
        'build_mode':'chunked_v7',
        'chunking':graph['chunking'],
        **context,
    }
