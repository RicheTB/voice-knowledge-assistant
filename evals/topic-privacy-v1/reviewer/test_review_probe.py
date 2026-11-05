import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from vka_core.billing import BillingRepository
from vka_core.privacy import PrivacyRepository
from vka_core.privacy_cli import _write, _manifest


def test_billing_free_text_in_identifiers_survives_and_returns_late():
    dsn = os.environ['PGTEST_DSN']
    p = PrivacyRepository(dsn)
    p.migrate()
    p.create_topic('review-owner', 'review-topic', 'private')
    b = BillingRepository(dsn)
    spec = dict(provider='deepseek', model_id='synthetic-model', endpoint='https://api.deepseek.com',
        price_version='PRIVATE-price-label', input_price_microusd_per_million=1000000,
        output_price_microusd_per_million=2000000, monthly_limit_microusd=1000,
        topic_limit_microusd=1000, call_limit_microusd=1000, input_token_limit=1000,
        output_token_limit=100, allowed_data=['question'], expires_at=(datetime.now(UTC)+timedelta(days=1)).isoformat())
    b.put_policy('review-owner', 'review-topic', spec, 0, 0)
    cid = str(uuid4())
    b.create_conversation('review-owner', 'review-topic', cid, 'private')
    started = b.begin('review-owner', 'review-topic', cid, 'chat-key', 'private question', str(uuid4()))
    op = b.admit('review-owner', 'review-topic', started['response']['response_id'], started['token'], None,
        b.context('review-owner', 'review-topic', cid)['revision'], 1, 'synthetic-model', 'f'*64, ['question'], 10, 5)
    b.mark_unknown('review-owner', op['operation']['operation_id'], op['dispatch_token'])
    prev = p.preview('review-owner', 'review-topic')
    p.purge('review-owner', 'review-topic', str(uuid4()), prev['confirmation_sha256'], 'review-topic', True)
    b.reconcile('review-owner', op['operation']['operation_id'], 'PRIVATE-late-receipt-key', 'settle_usage', 4, 2, 'secret reason', 'secret actor')
    with psycopg.connect(dsn) as c:
        grant = c.execute("SELECT spec::text FROM vka_billing.grants WHERE owner_id='review-owner'").fetchone()[0]
        operation = c.execute("SELECT spec::text FROM vka_billing.operations WHERE owner_id='review-owner'").fetchone()[0]
        receipt = c.execute("SELECT receipt_key,event::text FROM vka_billing.receipts WHERE owner_id='review-owner'").fetchone()
    assert 'PRIVATE-price-label' in grant and 'PRIVATE-price-label' in operation
    assert receipt[0] == 'PRIVATE-late-receipt-key' and 'secret reason' not in receipt[1]
    print('OBSERVED: private price label retained in grant/operation; late receipt key retained; event reason removed')


def test_cli_parent_link_and_manifest_hardlink(tmp_path):
    target = tmp_path / 'target'
    target.mkdir()
    alias = tmp_path / 'alias'
    alias.symlink_to(target, target_is_directory=True)
    _write(alias / 'output.json', {'synthetic': True})
    assert (target / 'output.json').exists()
    hard = tmp_path / 'hard.json'
    os.link(target / 'output.json', hard)
    assert _manifest(hard) == {'synthetic': True}
    print('OBSERVED: output traverses symlinked directory; hardlinked input accepted')
