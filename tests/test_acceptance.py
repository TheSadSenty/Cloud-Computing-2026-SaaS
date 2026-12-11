import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session


@pytest.fixture
def api():
    from url_shortener.db import Link, Tenant, engine

    tokens = {'invalid': 'unregistered-test-token'}
    tenants = {}

    with httpx.Client(base_url=os.getenv('SHORTENER_TEST_URL', 'http://127.0.0.1:8000')) as client:

        def headers(actor):
            return {'Authorization': f'Bearer {tokens[actor]}'} if actor else {}

        def request(actor, method, path, *, body=None, register_as='registered'):
            response = client.request(method, path, headers=headers(actor), json=body)
            received = response.headers.get('location', response.text)
            if path == '/register' and response.status_code == 201:
                registration = response.json()
                tokens[register_as] = registration['token']
                tenants[register_as] = registration['tenant_id']
                received = str(registration | {'token': '[redacted]'})
            sent = f' {body}' if body is not None else ''
            result = f' {received}' if received else ''
            print(f'{actor or "public"} {method} {response.request.url.path}{sent} -> {response.status_code}{result}')
            return response

        try:
            for actor in ('A', 'B'):
                registration = request(
                    None, 'POST', '/register', body={'name': f'Test tenant {actor}'}, register_as=actor
                )
                assert registration.status_code == 201
            with Session(engine) as session:
                tenant = session.get_one(Tenant, tenants['B'])
                tenant.plan = 'Pro'
                tenant.max_links = 5
                session.commit()
            for actor, plan, max_links in [('A', 'Basic', 2), ('B', 'Pro', 5)]:
                response = request(actor, 'GET', '/links')
                assert response.status_code == 200
                assert response.json() == {'plan': plan, 'max_links': max_links, 'total_clicks': 0, 'links': []}
            yield request
        finally:
            with Session(engine) as session:
                tenant_ids = list(tenants.values())
                session.execute(delete(Link).where(Link.tenant_id.in_(tenant_ids)))
                session.execute(delete(Tenant).where(Tenant.id.in_(tenant_ids)))
                session.commit()


def create(api, actor, name):
    return api(actor, 'POST', '/links', body={'target_url': f'https://example.org/{name}'})


def test_normal_use(api):
    for actor in ('A', 'B'):
        created = create(api, actor, f'{actor}/campaign')
        assert created.status_code == 201
        link = created.json()
        assert link['target_url'] == f'https://example.org/{actor}/campaign'
        path = f'/links/{link["id"]}'
        assert api(actor, 'GET', path).json() == link
        assert api(actor, 'GET', '/links').json()['links'] == [link]
        redirect = api(None, 'GET', link['short_url'])
        assert redirect.status_code == 307
        assert redirect.headers['location'] == link['target_url']
        assert api(actor, 'DELETE', path).status_code == 204
        assert api(None, 'GET', link['short_url']).status_code == 404
    assert api(None, 'GET', '/links').status_code == 401
    assert api('invalid', 'GET', '/links').status_code == 401
    assert api('A', 'POST', '/links', body={'target_url': 'file:///tmp/doc'}).status_code == 422


def test_tenant_isolation(api):
    created = create(api, 'B', 'private-management')
    assert created.status_code == 201
    link = created.json()
    path = f'/links/{link["id"]}'
    assert api('B', 'GET', path).json() == link
    for method in ('GET', 'DELETE'):
        rejected = api('A', method, path)
        assert rejected.status_code == 404
        assert rejected.json() == {'detail': 'Link not found.'}
    assert api('A', 'GET', '/links').json()['links'] == []
    assert api('B', 'GET', path).json() == link


def test_plan_limits(api):
    for actor, limit in [('A', 2), ('B', 5)]:
        for index in range(1, limit + 1):
            assert create(api, actor, f'link-{index}').status_code == 201
        before = api(actor, 'GET', '/links').json()
        assert len(before['links']) == limit
        rejected = create(api, actor, f'link-{limit + 1}')
        assert rejected.status_code == 409
        assert rejected.json() == {'detail': {'message': 'Link limit reached.', 'max_links': limit}}
        assert api(actor, 'GET', '/links').json() == before

    first_id = api('A', 'GET', '/links').json()['links'][0]['id']
    assert api('A', 'DELETE', f'/links/{first_id}').status_code == 204
    assert create(api, 'A', 'replacement').status_code == 201


def test_concurrent_creates_at_limit(api):
    assert create(api, 'A', 'first').status_code == 201
    barrier = Barrier(2)

    def create_after_barrier(name):
        barrier.wait(timeout=5)
        return create(api, 'A', name).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(create_after_barrier, ['second-1', 'second-2']))
    assert sorted(statuses) == [201, 409]
    assert len(api('A', 'GET', '/links').json()['links']) == 2


def test_registration_and_stats(api):
    assert api(None, 'POST', '/register', body={'name': '  '}).status_code == 422
    registered = api(None, 'POST', '/register', body={'name': '  Test Museum  '})
    assert registered.status_code == 201
    assert registered.headers['cache-control'] == 'no-store'
    data = registered.json()
    assert data['name'] == 'Test Museum'
    assert (data['plan'], data['max_links']) == ('Basic', 2)
    assert api('registered', 'GET', '/links').json()['links'] == []

    created = create(api, 'registered', 'museum')
    assert created.status_code == 201
    link = created.json()
    assert link['click_count'] == 0
    stats_path = f'/links/{link["id"]}/stats'
    assert api('A', 'GET', stats_path).status_code == 404
    assert api('registered', 'GET', stats_path).json() == {'id': link['id'], 'click_count': 0}

    barrier = Barrier(2)

    def follow(_):
        barrier.wait(timeout=5)
        return api(None, 'GET', link['short_url'])

    with ThreadPoolExecutor(max_workers=2) as pool:
        for redirect in pool.map(follow, range(2)):
            assert redirect.status_code == 307
            assert redirect.headers['location'] == link['target_url']

    assert api('registered', 'GET', stats_path).json() == {'id': link['id'], 'click_count': 2}
    assert create(api, 'registered', 'second-link').status_code == 201
    assert create(api, 'registered', 'over-quota').status_code == 409
    listed = api('registered', 'GET', '/links').json()
    assert listed['total_clicks'] == 2
    assert [item['click_count'] for item in listed['links']] == [2, 0]
    assert api('A', 'GET', '/links').json()['total_clicks'] == 0
