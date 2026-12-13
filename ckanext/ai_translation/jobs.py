"""Translations as background jobs, so a web worker never waits for the AI.

The page starts a job (``ai_translation_job_start``, with the same keys as ``ai_translation_translate_dataset``) and asks
how it is going (``ai_translation_job_status``). The web request does the quick part: access, the requests for the AI
(``actions.prepare_translation``) and the user's quota. A worker process (``ckan ai-translation worker``) does the slow
part (``actions.execute_translation``) within the limits in :mod:`limits`.

``ckanext.ai_translation.jobs``: ``auto`` (default) queues a request when a worker is listening and otherwise runs it in
the web request; ``on`` always queues; ``off`` never does. The queue is this extension's own, ``ai_translation``.
"""

from __future__ import annotations

import datetime
import logging

import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import actions, ai, limits
from ckanext.ai_translation.localization import _

log = logging.getLogger(__name__)

QUEUE = "ai_translation"
JOB_TIMEOUT = 300  # seconds a job may run
RESULT_TTL = 900  # seconds the answer waits to be fetched
ALIVE_SECONDS = 90  # our worker beats every ~45 s (worker_ttl=60); one silent for longer has died
STALE_SECONDS = 60  # one silent for longer has missed a beat: probably stopped, though still counted


# -- running a spec (in the web request without a worker, else in the worker) ----------------------------------------

def run_spec(spec):
    """The slow part of a request; returns the same data as the synchronous action would. No waiting between tries inside
    a web request (the server would kill it); a worker may wait."""
    inline = bool(spec.get("inline"))
    return limits.guarded(lambda: actions.execute_translation(spec), pauses=() if inline else None, inline=inline)


def run_inline(spec, user=""):
    """Run a spec in this web request, within the limits and the user's quota (the same as a queued job), without
    waiting between tries. Limits reached are a ValidationError with a message for the editor."""
    redis = limits.connection()
    claimed = False
    try:
        if redis is not None and user:
            limits.claim_job(redis, user, limits.setting("max_jobs_per_user"), limits.setting("max_per_user_per_day"))
            claimed = True
        return run_spec(dict(spec, inline=True))
    except limits.LimitError as error:
        raise toolkit.ValidationError({"ai": [str(error)]}) from error
    finally:
        if claimed:
            limits.finish_job(redis, user)


def _message(error):
    if isinstance(error, toolkit.ValidationError):
        for messages in error.error_dict.values():
            if messages:
                return str(messages[0])
    return str(error) or _("The AI request failed.")


def run_job(spec, user=""):
    """The job function the worker runs. Returns ``{"ok": True, "result": ...}`` or ``{"ok": False, "error": ...}``."""
    redis = limits.connection()
    try:
        return {"ok": True, "result": run_spec(spec)}
    except (ai.AIError, toolkit.ValidationError) as error:
        return {"ok": False, "error": _message(error)}
    except Exception:  # never a stack trace for the editor; the log has it
        log.exception("AI translation job failed")
        return {"ok": False, "error": _("The AI request failed.")}
    finally:
        if redis is not None and user:
            limits.finish_job(redis, user)


# -- queue --------------------------------------------------------------------------------------------------------------

def mode():
    value = str(toolkit.config.get("ckanext.ai_translation.jobs", "auto") or "auto").strip().lower()
    return value if value in ("auto", "on", "off") else "auto"


def worker_silences(queue_name=QUEUE):
    """Seconds since each listening job worker last showed a sign of life ([] without Redis).

    A worker silent for more than ``ALIVE_SECONDS`` has died and is left out. One that died less than that ago (with its
    container, say) still counts until then: its heartbeat looks like that of a live worker on another host.
    Workers must be started with ``ckan ai-translation worker``: a worker started otherwise beats too rarely to be counted.
    """
    try:
        from ckan.lib.jobs import get_queue
        from rq import Worker

        now = datetime.datetime.now(datetime.timezone.utc)
        silences = []
        for worker in Worker.all(queue=get_queue(queue_name)):
            beat = worker.last_heartbeat
            if beat is None:
                continue
            if beat.tzinfo is None:
                beat = beat.replace(tzinfo=datetime.timezone.utc)
            silent = (now - beat).total_seconds()
            if silent <= ALIVE_SECONDS:
                silences.append(max(0, int(silent)))
        return silences
    except Exception as error:
        log.warning("Cannot count job workers: %s", type(error).__name__)
        return []


def workers_listening(queue_name=QUEUE):
    """How many job workers listen on the queue and have shown a sign of life lately (0 without Redis)."""
    return len(worker_silences(queue_name))


def queueing():
    setting = mode()
    return setting == "on" or (setting == "auto" and workers_listening() > 0)


def enqueue(spec, user):
    from ckan.lib import jobs as ckan_jobs

    return ckan_jobs.enqueue(
        run_job, kwargs={"spec": spec, "user": user}, title="AI translation %s" % (spec.get("package_id") or "draft"),
        queue=QUEUE, rq_kwargs={"timeout": JOB_TIMEOUT, "result_ttl": RESULT_TTL, "failure_ttl": RESULT_TTL})


def _position(job):
    try:
        from ckan.lib.jobs import get_queue, remove_queue_name_prefix

        return get_queue(remove_queue_name_prefix(job.origin)).get_job_position(job)
    except Exception:
        return None


# -- actions ------------------------------------------------------------------------------------------------------------

def ai_translation_job_start(context, data_dict):
    """Start a translation (the keys are those of ``ai_translation_translate_dataset``). Returns ``{"state": "done",
    "result": ...}`` when it was run here (no worker listens), or ``{"state": "queued", "job_id": ..., "position": ...}``
    when a worker has it. Access is checked before anything is queued or spent."""
    user = (context.get("user") or "") if context else ""
    spec = actions.prepare_translation(context, data_dict)
    reason = ai.problem()
    if reason:   # the AI cannot be used: say so, queue nothing
        raise toolkit.ValidationError({"ai": [reason]})

    if not queueing():
        return {"state": "done", "result": run_inline(spec, user)}
    redis = limits.connection()
    if redis is not None and user:
        try:
            limits.claim_job(redis, user, limits.setting("max_jobs_per_user"), limits.setting("max_per_user_per_day"))
        except limits.LimitError as error:
            raise toolkit.ValidationError({"ai": [str(error)]}) from error
    try:
        job = enqueue(spec, user)
    except Exception:
        if redis is not None and user:
            limits.finish_job(redis, user)
        raise
    return {"state": "queued", "job_id": job.id, "position": _position(job)}


@toolkit.side_effect_free
def ai_translation_job_status(context, data_dict):
    """How a job is going: ``queued`` (with ``position``), ``running``, ``done`` (with ``result``) or ``failed`` (with
    ``error``). Only for the person who started it, and sysadmins."""
    from ckan.authz import is_sysadmin
    from ckan.lib import jobs as ckan_jobs

    user = (context.get("user") or "") if context else ""
    if not user:
        raise toolkit.NotAuthorized()
    job_id = str(data_dict.get("job_id") or "")
    if not job_id:
        raise toolkit.ValidationError({"job_id": ["Missing value"]})
    try:
        job = ckan_jobs.job_from_id(job_id)
    except KeyError:
        raise toolkit.ObjectNotFound(_("The AI request is no longer there. Start it again."))
    # Only a job of this extension: an id of another extension's job says nothing here.
    if job.func_name != "%s.run_job" % __name__:
        raise toolkit.ObjectNotFound(_("The AI request is no longer there. Start it again."))
    if job.kwargs.get("user") != user and not is_sysadmin(user):
        raise toolkit.NotAuthorized()
    status = job.get_status()
    if status == "finished":
        outcome = _return_value(job) or {}
        if outcome.get("ok"):
            return {"state": "done", "result": outcome.get("result")}
        return {"state": "failed", "error": outcome.get("error") or _("The AI request failed.")}
    if status in ("failed", "stopped", "canceled"):
        return {"state": "failed", "error": _("The AI request did not finish. Try again.")}
    if status == "started":
        return {"state": "running"}
    return {"state": "queued", "position": _position(job)}


def _return_value(job):
    """What the job returned: a method from rq 1.12 (CKAN 2.11 and later), a property in rq 1.11 (CKAN 2.10)."""
    value = job.return_value
    return value() if callable(value) else value
