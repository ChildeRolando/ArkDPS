"""Explicit consumer-only v6 wire contracts, never native capture authority.

The supplied amounts are independent contract literals. Legacy callback traces
and capture diagnostics are retained unchanged and remain counterfactuals.
"""
from copy import deepcopy

Q=1<<32


def with_consumer_totals(report, amounts, *, block_counts=None, omit_sources=()):
    result=deepcopy(report)
    assert not result.get('consumer_wire_overlay')
    hits={event['proof']['atomic_hp_pending']['frame_id']:event for event in result['events']
          if event['kind']=='damage_settlement'and 'atomic_hp_pending'in event.get('proof',{})}
    changed=[]
    for event in result['events']:
        if event['kind']!='atomic_hp_commit':continue
        body=event['proof']['atomic_hp_commit']
        assert body['version']==6
        for fact in body['components']:
            hit=hits[fact['frame_id']];source=hit['source']
            if source not in amounts or source in omit_sources:continue
            assert 'shield_total'not in fact,'A consumer overlay must not relabel native authority'
            nominal,hp,shield,terminal,*_=amounts[source]
            # These original layer receipts are consumer-wire inputs. Check
            # them against the independent amount contract before referencing.
            layers=fact['shield_layers']or[]
            assert sum(layer['absorbed']for layer in layers)==shield
            assert fact['terminal']['state']==terminal
            refs=[dict(layer_id=layer['layer_id'],entry_order=layer['entry_order'],
                       absorbed_bits=str(round(layer['absorbed']*Q)))for layer in layers]
            fact['version']=3
            fact['nominal']=dict(method='formula_matched_return',amount=nominal,cancel_reason=0)
            fact['mitigation']=dict(before=nominal*2,after=nominal)
            fact['shield_total']=dict(method='modifier_extra_data',entry_bits='0',return_bits=str(round(shield*Q)),
                amount=shield,block_count=(block_counts or{}).get(source,len(layers)),layer_bits=refs)
            changed.append(dict(frame_id=fact['frame_id'],source=source,nominal=nominal,hp=hp,
                                shield=shield,terminal=terminal))
    assert changed,'Consumer overlay did not find its intended contract'
    result['consumer_wire_overlay']=dict(domain='consumer_contract_only_not_native_authority',
        source='explicit independent amount literals',changed=changed,
        original_capture_diagnostics_retained=True,
        original_owned_read_failures=deepcopy((report.get('replay')or{}).get('owned_read_failures',[])))
    return result


def with_consumer_components(report, amounts):
    """Explicit old-component wire input, with no native total authority."""
    result=deepcopy(report)
    hits={event['proof']['atomic_hp_pending']['frame_id']:event for event in result['events']
          if event['kind']=='damage_settlement'and 'atomic_hp_pending'in event.get('proof',{})}
    changed=[]
    for event in result['events']:
        if event['kind']!='atomic_hp_commit':continue
        for fact in event['proof']['atomic_hp_commit']['components']:
            hit=hits[fact['frame_id']]
            if hit['source']not in amounts:continue
            nominal,hp,shield,terminal,*_=amounts[hit['source']]
            assert 'shield_total'not in fact
            fact['version']=1
            fact['nominal']=dict(method='formula_matched_return',amount=nominal,cancel_reason=0)
            fact['mitigation']=dict(before=nominal*2,after=nominal)
            fact['shield_layers']=[]if shield==0 else [dict(version=1,
                layer_id=hex(0x7100+fact['frame_id']),buff_uid=700,buff_key='consumer_wire_shield',
                entry_order=1,exit_order=2,before=shield+40,after=40,absorbed=shield,incoming=nominal)]
            assert fact['terminal']['state']==terminal
            changed.append(dict(frame_id=fact['frame_id'],source=hit['source'],nominal=nominal,hp=hp,shield=shield))
    assert changed
    result['consumer_wire_overlay']=dict(domain='consumer_contract_only_not_native_authority',
        source='explicit independent component and amount literals; no total',changed=changed,
        original_capture_diagnostics_retained=True,
        original_owned_read_failures=deepcopy((report.get('replay')or{}).get('owned_read_failures',[])))
    return result
