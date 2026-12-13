"""Translations as jobs: running without a worker, running through the queue, the quota, who may start one and who may
ask how it went. The AI is ckanext-ai-connector's fake; Redis is the real one, database 3 with queues of its own."""

import os

import pytest
from ckan import model as ckan_model
from ckan.plugins import toolkit
from ckan.tests import factories

from ckanext.ai_translation import actions, ai, jobs, limits
from ckanext.ai_translation.schema import build_profile

TEST_REDIS = os.environ.get("CKAN_REDIS_URL", "redis://redis:6379/1").rsplit("/", 1)[0] + "/3"
PROFILE = build_profile({"dataset_fields": [{"field_name": "title_translated", "form_languages": ["sv", "en"]}]},
                        source_language="sv")
ANSWER = {"title": "Bathing sites", "description": "", "keywords": []}

pytestmark = [
    pytest.mark.ckan_config("ckan.site_id", "ai_translation_test"),
    pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"),
    pytest.mark.usefixtures("with_plugins", "clean_db", "clean_redis"),
]


@pytest.fixture
def clean_redis(monkeypatch):
    """Limits go to database 3 and the queue gets a site id of its own, so the real dev Redis (its keys, its queues, a
    running dev worker) is never touched."""
    import redis as redis_lib

    redis = redis_lib.Redis.from_url(TEST_REDIS)
    try:
        redis.ping()
    except Exception:
        pytest.skip("no Redis")
    monkeypatch.setattr(limits, "connection", lambda: redis)
    monkeypatch.setitem(toolkit.config, "ckan.site_id", "ai_translation_test")

    def wipe():
        from ckan.lib.jobs import get_queue

        for key in redis.scan_iter(limits.KEY + "*"):
            redis.delete(key)
        get_queue(jobs.QUEUE).empty()  # test jobs must not wait for a real worker

    wipe()
    yield redis
    wipe()


@pytest.fixture
def fake(ai_connector_fake, monkeypatch):
    monkeypatch.setattr(actions, "active_profile", lambda: PROFILE)
    monkeypatch.setattr(jobs, "workers_listening", lambda queue_name=jobs.QUEUE: 0)
    ai_connector_fake.answers = lambda call: ANSWER
    return ai_connector_fake


def _editor_and_dataset():
    user = factories.User()
    org = factories.Organization(users=[{"name": user["name"], "capacity": "editor"}])
    return user, factories.Dataset(owner_org=org["id"], title="Badplatser")


def _context(user):
    return {"user": user["name"], "model": ckan_model, "session": ckan_model.Session}


def _start(user, dataset, **extra):
    return jobs.ai_translation_job_start(_context(user), dict({"id": dataset["id"]}, **extra))


def _work():
    from ckan.lib.jobs import get_queue
    from rq import SimpleWorker

    queue = get_queue(jobs.QUEUE)
    SimpleWorker([queue], connection=queue.connection).work(burst=True)


def test_without_a_worker_the_translation_runs_at_once(fake):
    user, dataset = _editor_and_dataset()
    started = _start(user, dataset)
    assert started["state"] == "done"
    assert started["result"]["suggestions"][0]["suggested_value"] == "Bathing sites"


def test_a_visitor_a_stranger_and_a_reader_may_not_start_one(fake):
    _user, dataset = _editor_and_dataset()
    with pytest.raises(toolkit.NotAuthorized):
        jobs.ai_translation_job_start({"user": "", "model": ckan_model}, {"id": dataset["id"]})
    with pytest.raises(toolkit.NotAuthorized):
        _start(factories.User(), dataset)
    reader = factories.User()
    org = factories.Organization(users=[{"name": reader["name"], "capacity": "member"}])
    private = factories.Dataset(owner_org=org["id"], private=True, title="Badplatser")
    with pytest.raises(toolkit.NotAuthorized):
        _start(reader, private)
    assert not fake.calls


@pytest.mark.ckan_config("ckan.auth.anon_create_dataset", "true")
@pytest.mark.ckan_config("ckan.auth.create_unowned_dataset", "true")
def test_an_anonymous_draft_never_reaches_the_ai_even_where_anyone_may_create_datasets(fake):
    """A portal may let anyone create datasets; a translation is still a paid call counted per user, so it needs one."""
    anonymous = {"user": "", "model": ckan_model}
    draft = {"title": "Badplatser", "title_translated-sv": "Badplatser"}
    toolkit.check_access("package_create", dict(anonymous), {})   # the portal does let anyone create a dataset
    with pytest.raises(toolkit.NotAuthorized):
        jobs.ai_translation_job_start(dict(anonymous), {"dataset": draft})
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_translate_dataset")(dict(anonymous), {"dataset": draft})
    assert not fake.calls
    user = factories.User()   # a signed-in user may, as before
    assert jobs.ai_translation_job_start(_context(user), {"dataset": draft})["state"] == "done"


def test_without_a_usable_connection_nothing_is_queued(fake, monkeypatch):
    monkeypatch.setattr(ai, "problem", lambda: "The AI is not set up.")
    monkeypatch.setattr(jobs, "queueing", lambda: True)
    monkeypatch.setattr(jobs, "enqueue", lambda *args, **kwargs: pytest.fail("nothing may be queued"))
    user, dataset = _editor_and_dataset()
    with pytest.raises(toolkit.ValidationError) as raised:
        _start(user, dataset)
    assert raised.value.error_dict["ai"] == ["The AI is not set up."]


def test_a_provider_error_is_an_error_message(fake):
    fake.answers = lambda call: RuntimeError("key sk-secret rejected")
    user, dataset = _editor_and_dataset()
    with pytest.raises(toolkit.ValidationError) as raised:
        _start(user, dataset)
    assert raised.value.error_dict["ai"] == ["The AI provider could not translate the texts."]


@pytest.mark.ckan_config("ckanext.ai_translation.jobs", "on")
def test_through_the_queue_a_worker_answers_and_only_the_owner_may_ask(fake):
    user, dataset = _editor_and_dataset()
    started = _start(user, dataset)
    assert started["state"] == "queued" and started["job_id"]
    assert jobs.ai_translation_job_status(_context(user), {"job_id": started["job_id"]})["state"] == "queued"
    assert not fake.calls

    _work()

    done = jobs.ai_translation_job_status(_context(user), {"job_id": started["job_id"]})
    assert done["state"] == "done" and done["result"]["suggestions"][0]["suggested_value"] == "Bathing sites"
    with pytest.raises(toolkit.NotAuthorized):
        jobs.ai_translation_job_status(_context(factories.User()), {"job_id": started["job_id"]})
    with pytest.raises(toolkit.NotAuthorized):
        jobs.ai_translation_job_status({"user": ""}, {"job_id": started["job_id"]})
    assert jobs.ai_translation_job_status(_context(factories.Sysadmin()), {"job_id": started["job_id"]})["state"] == "done"
    redis = limits.connection()
    assert int(redis.get("%sactive:%s" % (limits.KEY, user["name"])) or 0) == 0  # the job's place is given back


@pytest.mark.ckan_config("ckanext.ai_translation.jobs", "on")
def test_a_failed_job_says_why_without_a_stack_trace(fake):
    fake.answers = lambda call: RuntimeError("key sk-secret rejected")
    user, dataset = _editor_and_dataset()
    started = _start(user, dataset)
    _work()
    status = jobs.ai_translation_job_status(_context(user), {"job_id": started["job_id"]})
    assert status == {"state": "failed", "error": "The AI provider could not translate the texts."}


@pytest.mark.ckan_config("ckanext.ai_translation.jobs", "on")
@pytest.mark.ckan_config("ckanext.ai_translation.max_jobs_per_user", "2")
def test_a_user_cannot_have_more_jobs_than_the_quota(fake):
    user, dataset = _editor_and_dataset()
    _start(user, dataset)
    _start(user, dataset)
    with pytest.raises(toolkit.ValidationError) as raised:
        _start(user, dataset)
    assert "2 AI requests" in str(raised.value)


def test_the_status_of_another_extensions_job_is_not_shown(fake):
    from ckan.lib import jobs as ckan_jobs

    user, _dataset = _editor_and_dataset()
    other = ckan_jobs.enqueue(print, kwargs={"user": user["name"]}, queue=jobs.QUEUE)
    with pytest.raises(toolkit.ObjectNotFound):
        jobs.ai_translation_job_status(_context(user), {"job_id": other.id})


def test_a_translation_is_tried_again_after_a_rate_limit(monkeypatch):
    class Limited(Exception):
        status_code = 429

    calls = []

    def execute(spec):
        calls.append(1)
        error = ai.AIError("limited")
        error.__cause__ = Limited()
        raise toolkit.ValidationError({"ai": ["limited"]}) from error

    monkeypatch.setattr(jobs.actions, "execute_translation", execute)
    monkeypatch.setattr(limits, "retry_pauses", lambda config=None: (0.0, 0.0))
    outcome = jobs.run_job({"kind": "translate"}, "")
    assert outcome["ok"] is False and len(calls) == 3
    calls.clear()
    jobs.run_job({"kind": "translate", "inline": True}, "")
    assert len(calls) == 1  # inside a web request nobody waits for a new try


def test_a_rate_limit_from_the_service_is_tried_again_and_counted(fake, monkeypatch):
    """The real chain: the connector's AIError (429, retryable) under the action's ValidationError, which the limits read
    to try again after the pauses (in a worker) and to count."""
    class RateLimited(Exception):
        status_code = 429

    fake.answers = lambda call: RateLimited("slow down")
    monkeypatch.setattr(limits, "retry_pauses", lambda config=None: (0.0, 0.0))
    user, dataset = _editor_and_dataset()
    spec = actions.prepare_translation(_context(user), {"id": dataset["id"]})
    outcome = jobs.run_job(spec, "")
    assert outcome["ok"] is False and "too many calls" in outcome["error"]
    assert len(fake.calls) == 6   # three rounds, each tried twice by the client
    assert limits.hits_today(limits.connection())["rate_limited"] == 3


def test_the_daily_quota_counts_without_a_worker_too(fake):
    user, dataset = _editor_and_dataset()
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(toolkit.config, "ckanext.ai_translation.max_per_user_per_day", "1")
        assert _start(user, dataset)["state"] == "done"
        with pytest.raises(toolkit.ValidationError) as raised:
            toolkit.get_action("ai_translation_translate_dataset")(_context(user), {"id": dataset["id"]})
    assert "daily limit" in str(raised.value)
    assert len(fake.calls) == 1


def test_the_mode_follows_the_workers_without_a_restart(fake, monkeypatch):
    user, dataset = _editor_and_dataset()
    assert _start(user, dataset)["state"] == "done"      # no worker: in the page
    monkeypatch.setattr(jobs, "workers_listening", lambda queue_name=jobs.QUEUE: 1)
    assert _start(user, dataset)["state"] == "queued"    # a worker appears: queued
    monkeypatch.setattr(jobs, "workers_listening", lambda queue_name=jobs.QUEUE: 0)
    assert _start(user, dataset)["state"] == "done"      # it goes away: in the page again


def test_a_worker_that_stopped_beating_is_not_counted(monkeypatch):
    import datetime
    from types import SimpleNamespace

    import rq

    now = datetime.datetime.now(datetime.timezone.utc)
    beats = [now - datetime.timedelta(seconds=20), now - datetime.timedelta(minutes=5), None]
    monkeypatch.setattr(rq.Worker, "all", classmethod(
        lambda cls, queue=None: [SimpleNamespace(last_heartbeat=b) for b in beats]))
    assert jobs.workers_listening() == 1
    assert jobs.worker_silences() == [20]


def test_inside_a_web_request_a_busy_service_is_an_error_not_a_wait(fake):
    user, dataset = _editor_and_dataset()
    redis = limits.connection()
    for n in range(4):
        limits.try_acquire(redis, 4, "taken%d" % n)
    with pytest.raises(toolkit.ValidationError) as raised:
        _start(user, dataset)
    assert "busy" in str(raised.value)
    assert not fake.calls


def test_without_redis_the_translation_still_runs(fake, monkeypatch):
    monkeypatch.setattr(limits, "connection", lambda: None)
    user, dataset = _editor_and_dataset()
    assert _start(user, dataset)["state"] == "done"


def test_the_worker_command_listens_on_translations_own_queue(monkeypatch):
    from click.testing import CliRunner

    from ckanext.ai_translation import cli

    seen = {}

    class Worker:
        def __init__(self, queues, **ttl):   # worker_ttl or default_worker_ttl, as the installed rq names it
            seen.update(queues=queues, ttl=next(iter(ttl.values())))

        def work(self, burst):
            seen["burst"] = burst

    monkeypatch.setattr("ckan.lib.jobs.Worker", Worker)
    result = CliRunner().invoke(cli.ai_translation, ["worker", "--burst"])
    assert result.exit_code == 0, result.output
    assert seen == {"queues": ["ai_translation"], "ttl": 60, "burst": True}



def test_the_worker_command_starts_a_real_worker_with_a_one_minute_time_to_live(monkeypatch):
    """rq 1.16 (CKAN 2.11) refuses ``worker_ttl`` and calls it ``default_worker_ttl``; rq 2 (CKAN 2.12) has
    ``worker_ttl``. The command must start on all of them (install test 2026-12-01: it crashed on 2.11). rq 1.11
    (CKAN 2.10) keeps the value only as ``default_worker_ttl``. CKAN's real Worker is made; only its work loop is
    replaced."""
    from click.testing import CliRunner

    from ckanext.ai_translation.cli import worker

    seen = {}
    monkeypatch.setattr("ckan.lib.jobs.Worker.work",
                        lambda self, burst=False: seen.update(ttl=getattr(self, "worker_ttl", None) or self.default_worker_ttl, burst=burst,
                                                              queues=[q.name.split(":")[-1] for q in self.queues]))
    result = CliRunner().invoke(worker, ["--burst"])
    assert result.exit_code == 0, result.output
    assert seen["ttl"] == 60 and seen["burst"] is True
    assert sorted(seen["queues"]) == sorted(["ai_translation"])
