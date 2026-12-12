"""Pure retained-evidence fixtures, no target requests."""
import json
import pytest
from app.crawler.technology_observations import project

ROOT = "https://fixture.example.org/"


def html(head="", body="", classes=""):
    return f'<html><head>{head}</head><body class="{classes}">{body}</body></html>'


def row(ident, path, kind="image", **changes):
    return dict(dict(id=ident, redacted_url=ROOT+path, resource_type=kind, method="GET",
                     blocked_by_policy=False, response_status=200, failure_reason=None), **changes)


def tech(result):
    return {x["identity"]:x for x in result["technologies"]}


def test_metadata_assets_and_ambiguous_divi():
    doc=html('<meta name="generator" content="WordPress 6.8"><meta name="generator" content="Divi v.4.1.2">'
             '<meta name="generator" content="WooCommerce 9.0.1"><meta name="generator" content="Site Kit by Google 1.2.3">',
             '<script src="/wp-content/plugins/gravityforms/form.js?ver=3.1"></script>', 'wp-theme-Divi')
    r=tech(project(doc,ROOT)); assert set(r)=={'platform/wordpress','themes/Divi','plugins/woocommerce','plugins/google-site-kit','plugins/gravityforms'}
    assert r['themes/Divi']['catalog']['state']=='publisher_identity_matched'
    assert r['plugins/gravityforms']['evidence'][0]['asset_version_hint']=='3.1'
    assert r['plugins/woocommerce']['evidence'][0]['declared_version']=='9.0.1'
    assert set(tech(project(html('<meta name="generator" content="Divi v.4.1.2">'),ROOT)))=={'product/divi'}


def test_image_and_optimization_families_distinct_from_plugin_installation():
    doc=html('<link rel="stylesheet" href="/wp-content/litespeed/css/abc.css">',
             '<img src="/wp-content/plugins/business-reviews-bundle/assets/img/avatar.png">')
    r=tech(project(doc,ROOT)); assert set(r)=={'signal/litespeed','plugins/business-reviews-bundle'}
    assert r['signal/litespeed']['catalog']['state']=='asset_family_reference'
    assert r['plugins/business-reviews-bundle']['evidence'][0]['state']=='referenced'


def test_network_outcomes_preserve_blocked_failed_and_observed():
    path='wp-content/plugins/business-reviews-bundle/assets/img/avatar.png'
    rows=[row(1,path),row(2,path,blocked_by_policy=True,response_status=None),row(3,path,response_status=404),row(4,path,failure_reason='failed')]
    result=project(html(),ROOT,network=rows,network_complete=False)
    assert [e['state'] for e in tech(result)['plugins/business-reviews-bundle']['evidence']]==['response_observed','blocked','attempted','attempted']
    assert result['coverage']['network']=='partial'
    assert result['coverage']['network_rows']==4


def test_foreign_inert_and_type_mismatched_assets_excluded():
    doc=html(body='<template><img src="/wp-content/plugins/hidden/avatar.png"></template>'
             '<script>"<img src=/wp-content/plugins/hidden/avatar.png>"</script>'
             '<img src="https://elsewhere.example.org/wp-content/plugins/foreign/avatar.png">'
             '<script src="/wp-content/plugins/wrong/avatar.png"></script>'
             '<script type="application/json" src="/wp-content/plugins/json/a.js"></script>'
             '<img src="/wp-content/plugins/nope/../avatar.png">')
    rows=[row(1,'wp-content/plugins/foreign/a.png',redacted_url='https://elsewhere.example.org/wp-content/plugins/foreign/a.png'),row(2,'wp-content/plugins/action/a.png',method='POST')]
    assert not tech(project(doc,ROOT,network=rows))


def test_base_and_case_preserved_unknown_candidates_and_query_not_exported():
    doc=html('<base href="https://elsewhere.example.org/">', '<img src="/wp-content/plugins/nope/a.png">'
             '<script src="https://fixture.example.org/wp-content/themes/Custom/a.js?ver=1.2&token=secret"></script>')
    result=project(doc,ROOT); assert set(tech(result))=={'themes/Custom'}
    assert tech(result)['themes/Custom']['catalog']['state']=='unresolved_candidate'
    assert 'secret' not in json.dumps(result) and result['coverage']['html']=='partial'


def test_deterministic_and_no_network_claim_without_rows():
    doc=html(body='<img src="/wp-content/plugins/custom/a.png">')
    r=project(doc,ROOT); assert r==project(doc,ROOT)
    assert r['coverage']['network']=='not_supplied'
    with pytest.raises(ValueError):project(doc,ROOT,network_complete=True)
    with pytest.raises(ValueError):project(doc,ROOT,network=[row(1,'x'),row(1,'y')])
    with pytest.raises(ValueError):project('x'*2_000_001,ROOT)


def test_bounded_component_inventory_reports_limit():
    result=project(html(body=''.join(f'<img src="/wp-content/plugins/candidate-{i}/a.png">' for i in range(100))),ROOT)
    assert len(result['technologies'])==64 and result['coverage']['clue_budget_limited']
    assert result['coverage']['html']=='partial'
