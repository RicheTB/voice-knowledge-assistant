"""Independent PG probe. Run only against the script-owned disposable test cluster."""
import os
from pathlib import Path
from uuid import uuid4
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from vka_core.authorized_chat import AuthorizedChatRepository
from vka_core.source_jobs import SourceRepository
from vka_core.workspace import WorkspaceRepository
from vka_core.privacy import PrivacyRepository

@pytest.fixture
def dsn():
    admin = os.environ.get('PGTEST_DSN')
    root = os.environ.get('PGTEST_CLUSTER_ROOT')
    if not admin or not root:
        pytest.skip('requires script-owned disposable PG cluster')
    root = Path(root).resolve()
    assert root.name.startswith('vka-pg-') and root.parent == Path('/private/tmp')
    assert conninfo_to_dict(admin)['host'] == str(root / 'socket')
    assert (root / 'DEV002_TEST_CLUSTER').is_file()
    name = 'test_' + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        yield make_conninfo(admin, dbname=name)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))

def test_first_upload_invalidates_previously_empty_topic(dsn):
    source = SourceRepository(dsn)
    PrivacyRepository(dsn).migrate()
    chat = AuthorizedChatRepository(dsn)
    WorkspaceRepository(dsn).create_topic('owner', 'topic', '合成主题')
    assert chat.empty_topic('owner', 'topic')
    source.submit_upload('owner', 'topic', 'one', b'synthetic content', 'text/plain', 'upload')
    assert not chat.empty_topic('owner', 'topic'), 'pending uploaded material must not be treated as empty'

from vka_core.chat_contracts import INSUFFICIENT_ANSWERS
from vka_core.chat_stream import ChatStreamRepository, StreamError
from vka_core.research import ResearchRepository

@pytest.fixture
def scenario(dsn):
    source = SourceRepository(dsn)
    PrivacyRepository(dsn).migrate()
    chat = AuthorizedChatRepository(dsn)
    chat.auto_research_enabled = True
    WorkspaceRepository(dsn).create_topic('owner', 'topic', '合成主题')
    research = ResearchRepository(dsn)
    research.set_policy('owner', 'topic', mode='progressive', allowed_hosts=['example.org'], ttl_seconds=600)
    research.set_research_policy('owner', 'topic', 0, enabled=True, urls=['https://example.org/a'], max_runs=2, per_run_request_limit=2, total_request_limit=4, run_seconds=120, ttl_seconds=600)
    return source, chat, research

def begin_empty(chat):
    conversation = str(uuid4())
    chat.create_conversation('owner', 'topic', conversation, '合成会话')
    started = chat.begin('owner', 'topic', conversation, 'key', '合成问题', str(uuid4()))
    revision = chat.context('owner', 'topic', conversation)['revision']
    result = dict(status='insufficient_evidence', answer=INSUFFICIENT_ANSWERS['no_candidates'], citations=[], snapshot=None, context_revision=revision, context_limited=False, usage={'input_tokens': 0, 'output_tokens': 0}, model_id=None, evidence_assessment={'outcome':'no_candidates', 'provided_count':0})
    return started, revision, result

def commit(chat, started, revision, result):
    return chat.finish('owner', 'topic', started['response']['response_id'], started['token'], result, None, revision)

def test_first_upload_between_empty_check_and_finish_is_rejected(scenario):
    source, chat, research = scenario
    started, revision, result = begin_empty(chat)
    assert chat.empty_topic('owner', 'topic')
    source.submit_upload('owner', 'topic', 'one', b'synthetic content', 'text/plain', 'upload')
    assert not commit(chat, started, revision, result)
    assert research.response_run('owner', 'topic', started['response']['response_id'])['run'] is None

def test_auto_collection_itself_does_not_invalidate_delivery_but_later_upload_does(scenario):
    source, chat, research = scenario
    started, revision, result = begin_empty(chat)
    assert chat.empty_topic('owner', 'topic')
    assert commit(chat, started, revision, result)
    rid = started['response']['response_id']
    assert research.response_run('owner', 'topic', rid)['run']['decision'] == 'queued'
    reader = ChatStreamRepository(chat._dsn, result_guard=chat._finish_guard)
    assert reader.snapshot('owner', 'topic', rid)['response']['state'] == 'succeeded'
    source.submit_upload('owner', 'topic', 'one', b'synthetic content', 'text/plain', 'upload')
    with pytest.raises(StreamError):
        reader.snapshot('owner', 'topic', rid)
