"""Generic WordPress object fixtures; no network and no private case data."""

import hashlib
import json

import pytest

from app.crawler.wordpress_objects import bind_snapshot, extract

URL = "https://fixture.example.org/services/"


def document(body: str = "", classes: str = "page page-id-42 wp-theme-Divi", head: str = "") -> str:
    return ('<html><head><meta name="generator" content="WordPress 6.8">'+head+
            '</head><body class="'+classes+'">'+body+'</body></html>')


def test_scoped_identity_and_component_types():
    html = document('<article id="post-55"><img class="wp-image-12"></article>'
                    '<li id="menu-item-42"></li><form id="gform_42"></form>'
                    '<div data-elementor-type="header" data-elementor-id="42"></div>',
                    'page page-id-42 parent-pageid-2 wp-theme-Divi wp-child-theme-Child page-template-wide')
    result = extract(html, URL)
    assert result['primary_candidates'] == [dict(kind='page', value=42)]
    assert result['primary_identity_state'] == 'candidate'
    assert {(r['kind'],r['value']) for r in result['records']} == {
        ('page',42),('parent_page',2),('theme','Divi'),('child_theme','Child'),('template','wide'),
        ('article_post',55),('media',12),('menu_item',42),('gravity_form',42),('elementor_document',42)}
    assert result['input_sha256'] == hashlib.sha256(html.encode()).hexdigest()
    assert json.dumps(result,sort_keys=True) == json.dumps(extract(html,URL),sort_keys=True)


def test_inert_and_wrong_element_do_not_create_primary_objects():
    result = extract(document('<template><body class="page-id-999"><img class="wp-image-99"></body></template>'
                              '<script>"<img class=wp-image-33>"</script><div class="page-id-88 wp-image-77"></div>'),URL)
    assert result['primary_candidates'] == [dict(kind='page',value=42)]
    assert not any(r['kind']=='media' for r in result['records'])


def test_conflicting_body_ids_and_duplicate_attributes_are_qualified():
    result = extract(document(classes='page-id-42 postid-43 wp-theme-Divi'),URL)
    assert result['primary_identity_state'] == 'ambiguous'
    broken = document().replace('<body class=', '<body class="page-id-999" class=')
    result = extract(broken,URL)
    assert result['coverage'] == 'partial' and result['primary_candidates'] == []
    assert 'ambiguous_attributes' in result['gaps']


def test_public_references_are_not_collection_targets():
    result = extract(document(head='<link rel="canonical" href="/services/">'
                             '<link rel="shortlink" href="/?page_id=42">'
                             '<link rel="alternate" type="application/json" href="/wp-json/wp/v2/pages/42">'
                             '<link rel="canonical" href="https://other.example.org/path">'
                             '<link rel="shortlink" href="/?p=42&token=private">'),URL)
    assert [r['kind'] for r in result['references']] == ['canonical','shortlink','rest_representation']
    assert all(r['collection_authorized'] is False for r in result['references'])
    assert 'private' not in json.dumps(result)
    assert result['coverage'] == 'partial'


def test_base_and_ambiguous_references_not_resolved():
    result=extract(document(head='<base href="https://elsewhere.example.org/">'
                            '<link rel="canonical" href="../path">'
                            '<link rel="alternate" type="application/json" href="https://fixture.example.org/wp-json/wp/v2/posts/7">'),URL)
    assert [r['kind'] for r in result['references']] == ['rest_representation']
    assert 'reference_omitted' in result['gaps']


def test_non_wordpress_and_different_observation_identity():
    result = extract('<html><body class="page-id-42"><img class="wp-image-42"></body></html>',URL)
    assert not result['records'] and result['primary_identity_state']=='unknown'
    a=extract(document(),URL); b=extract(document(),'https://fixture.example.org/new/'); c=extract(document(),'https://other.example.org/')
    assert a['primary_candidates']==b['primary_candidates']==c['primary_candidates']
    assert len({x['document_url'] for x in (a,b,c)})==3


def test_bounded_records_and_input():
    result=extract(document(''.join(f'<img class="wp-image-{i}">' for i in range(1,600))),URL)
    assert len(result['records'])==512 and 'record_budget' in result['gaps']
    with pytest.raises(ValueError):
        extract('x'*2_000_001,URL)
    with pytest.raises(ValueError):
        extract(document(),URL+'?private=secret')


def test_snapshot_binding_keeps_raw_and_decoded_hashes_and_site_namespace():
    raw=document('caf\u00e9').encode('latin-1')
    options=dict(expected_sha256=hashlib.sha256(raw).hexdigest(),encoding='latin-1',
                 snapshot_id=10,scan_id=2,resource_id=3,site_id=4,site_root='https://fixture.example.org/',
                 requested_url=URL,final_url=URL,captured_at='2026-12-12T00:00:00+00:00')
    result=bind_snapshot(raw,**options)
    assert result['source']['raw_sha256']==options['expected_sha256']
    assert result['input_sha256']!=result['source']['raw_sha256']
    assert result['source']['site_id']==4 and result['source']['snapshot_id']==10
    assert bind_snapshot(raw,**dict(options,site_id=5))['source']!=result['source']
    for changes in (dict(expected_sha256='0'*64),dict(site_root='https://other.example.org/'),
                    dict(site_root='https://fixture.example.org/blog/'),dict(captured_at='2026-12-12'),
                    dict(encoding='not-an-encoding')):
        with pytest.raises(ValueError):
            bind_snapshot(raw,**dict(options,**changes))
