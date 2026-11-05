"""Independent DEV022 fix1 checks; only synthetic data and owned directories."""
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from vka_core.billing import BillingError, BillingRepository
from vka_core.privacy import PrivacyRepository
from vka_core import privacy_cli as cli


def _spec():
    return dict(provider='deepseek', model_id='PRIVATE-model', endpoint='https://api.deepseek.com',
        price_version='PRIVATE-price', input_price_microusd_per_million=1000000,
        output_price_microusd_per_million=2000000, monthly_limit_microusd=1000,
        topic_limit_microusd=1000, call_limit_microusd=1000, input_token_limit=1000,
        output_token_limit=100, allowed_data=['question'], expires_at=(datetime.now(UTC)+timedelta(days=1)).isoformat())


def _admit(b, topic, name):
    owner = 'fix-owner'
    cid = str(uuid4())
    b.create_conversation(owner, topic, cid, 'private')
    begun = b.begin(owner, topic, cid, name, 'private question', str(uuid4()))
    return b.admit(owner, topic, begun['response']['response_id'], begun['token'], None,
        b.context(owner, topic, cid)['revision'], b.summary(owner, topic)['grant']['version'],
        'PRIVATE-model', 'f'*64, ['question'], 10, 5)


def _id(op):
    return op['operation']['operation_id']


def test_reviewfix_billing_retries_money_and_erasure():
    dsn = os.environ['PGTEST_DSN']
    owner, topic = 'fix-owner', 'fix-topic'
    p = PrivacyRepository(dsn); p.migrate(); p.create_topic(owner, topic, 'private')
    p.create_topic(owner, 'fix-other', 'other')
    b = BillingRepository(dsn); b.put_policy(owner, topic, _spec(), 0, 0)
    preauto, premanual, lateauto, latemanual = [_admit(b, topic, str(uuid4())) for _ in range(4)]
    b.settle(owner, _id(preauto), preauto['dispatch_token'], 4, 2, 'PRIVATE-preauto')
    b.mark_unknown(owner, _id(premanual), premanual['dispatch_token'])
    b.reconcile(owner, _id(premanual), 'PRIVATE-premanual', 'settle_usage', 4, 2, 'private-reason', 'private-actor')
    b.mark_unknown(owner, _id(latemanual), latemanual['dispatch_token'])
    before = b.summary(owner, topic)
    assert (before['spent'], before['reserved']) == (16, 40)
    preview = p.preview(owner, topic)
    p.purge(owner, topic, str(uuid4()), preview['confirmation_sha256'], topic, True)
    after = b.summary(owner, topic)
    assert (after['spent'], after['reserved'], after['topic_spent'], after['topic_reserved']) == (16, 40, 16, 40)
    assert b.settle(owner, _id(preauto), preauto['dispatch_token'], 4, 2, 'PRIVATE-preauto')['actual_microusd'] == 8
    with pytest.raises(BillingError, match='idempotency_conflict'):
        b.reconcile(owner, _id(premanual), 'PRIVATE-premanual', 'settle_usage', 4, 2, 'private-reason', 'private-actor')
    assert b.settle(owner, _id(lateauto), lateauto['dispatch_token'], 4, 2, 'PRIVATE-lateauto')['actual_microusd'] == 8
    assert b.settle(owner, _id(lateauto), lateauto['dispatch_token'], 4, 2, 'PRIVATE-lateauto')['actual_microusd'] == 8
    assert b.reconcile(owner, _id(latemanual), 'PRIVATE-latemanual', 'settle_usage', 4, 2, 'private-late-reason', 'private-late-actor')['actual_microusd'] == 8
    assert b.reconcile(owner, _id(latemanual), 'PRIVATE-latemanual', 'settle_usage', 4, 2, 'another', 'another')['actual_microusd'] == 8
    summary = b.summary(owner, topic)
    assert (summary['spent'], summary['reserved'], summary['topic_spent'], summary['topic_reserved']) == (32, 0, 32, 0)
    b.put_policy(owner, 'fix-other', _spec(), summary['owner_version'], 0)
    other = _admit(b, 'fix-other', 'other')
    for key in ('PRIVATE-preauto', 'PRIVATE-premanual', 'PRIVATE-lateauto', 'PRIVATE-latemanual'):
        with pytest.raises(BillingError, match='idempotency_conflict'):
            b.settle(owner, _id(other), other['dispatch_token'], 4, 2, key)
    with psycopg.connect(dsn) as c:
        grant = c.execute('SELECT spec::text FROM vka_billing.grants WHERE owner_id=%s AND topic_id=%s', (owner, topic)).fetchone()[0]
        operations = c.execute('SELECT spec::text,snapshot,payload_sha256 FROM vka_billing.operations WHERE owner_id=%s AND topic_id=%s', (owner, topic)).fetchall()
        receipts = c.execute('SELECT r.receipt_key,r.event::text FROM vka_billing.receipts r JOIN vka_billing.operations o USING(operation_id) WHERE o.owner_id=%s AND o.topic_id=%s', (owner, topic)).fetchall()
    assert 'PRIVATE-' not in grant and len(operations) == 4 and len(receipts) == 4
    assert all('PRIVATE-' not in spec and snap is None and digest == '0'*64 for spec,snap,digest in operations)
    assert all('PRIVATE-' not in key and 'private-' not in event for key,event in receipts)


def test_reviewfix_cli_links_and_pinned_parent(tmp_path, monkeypatch):
    root = tmp_path.resolve(); target = root/'target'; target.mkdir()
    alias = root/'alias'; alias.symlink_to(target, target_is_directory=True)
    with pytest.raises(OSError): cli._write(alias/'out.json', {'x': 1})
    (target/'input.json').write_text('{"x":1}')
    os.link(target/'input.json', root/'hard.json')
    with pytest.raises(ValueError): cli._manifest(root/'hard.json')
    parent = root/'parent'; parent.mkdir(); moved = root/'moved'; outside = root/'outside'; outside.mkdir()
    real_open = os.open; swapped = False
    def racing_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == 'out.json' and kwargs.get('dir_fd') is not None and not swapped:
            swapped = True; parent.rename(moved); parent.symlink_to(outside, target_is_directory=True)
        return real_open(path, flags, *args, **kwargs)
    monkeypatch.setattr(os, 'open', racing_open)
    cli._write(parent/'out.json', {'x': 1})
    assert swapped and (moved/'out.json').exists() and not (outside/'out.json').exists()


def test_reviewfix_cli_preflight_parent_replacement_not_redirected(tmp_path, monkeypatch):
    root = tmp_path.resolve(); parent = root/'parent'; parent.mkdir(); moved = root/'moved'
    output = parent/'receipt.json'
    monkeypatch.setattr(cli, 'load_settings', lambda: SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda:'synthetic')))
    class FakeRepo:
        def __init__(self, dsn): pass
        def purge(self, *args):
            parent.rename(moved); parent.mkdir()
            return {'state':'purged'}
    monkeypatch.setattr(cli, 'PrivacyRepository', FakeRepo)
    status = cli.main(['purge','--owner-id','owner','--topic-id','topic','--key',str(uuid4()),
        '--expected-sha256','a'*64,'--confirm-topic-id','topic','--acknowledge-backups','--output',str(output)])
    assert not output.exists(), f'receipt redirected into replacement directory after preflight; status={status}'
    assert status == 3 or (moved/'receipt.json').exists()
