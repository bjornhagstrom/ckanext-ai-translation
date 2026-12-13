"""Command line: ``ckan -c $CKAN_INI ai-translation propose|doctor|migrate-multilingual|worker``."""

import time

import click


def worker_ttl(seconds):
    """The worker's time to live as the installed rq names it: ``worker_ttl`` from rq 2 (CKAN 2.12), else
    ``default_worker_ttl`` (rq 1.16, CKAN 2.11, which refuses ``worker_ttl``). CKAN's own Worker takes ``**kwargs``
    and hands them to rq's, so it is rq's constructor that is asked."""
    import inspect

    import rq

    names = inspect.signature(rq.Worker.__init__).parameters
    if "worker_ttl" in names or "default_worker_ttl" not in names:
        return {"worker_ttl": seconds}
    return {"default_worker_ttl": seconds}


@click.group("ai-translation", short_help="AI translation commands.")
def ai_translation():
    pass


@ai_translation.command(
    "migrate-multilingual",
    short_help="Copy existing titles and descriptions into the multilingual fields.")
@click.option("--dry-run", is_flag=True, help="Show what would change, change nothing.")
def migrate_multilingual(dry_run):
    """After adding title_translated and notes_translated to the schema: fill them from the existing text."""
    from ckanext.ai_translation import multilingual

    count = multilingual.migrate(dry_run=dry_run, echo=click.echo)
    click.echo("%s %d dataset(s)." % ("Dry run:" if dry_run else "Updated and reindexed", count))


@ai_translation.command("worker", short_help="Run a worker that does the translations waiting in the queue.")
@click.option("--burst", is_flag=True, help="Stop when the queue is empty.")
def worker(burst):
    """Run the translations that editors have queued (queue 'ai_translation'). Start as many as the AI service allows at
    a time; ``ckanext.ai_translation.max_concurrent`` keeps them all within that."""
    from ckan.lib.jobs import Worker

    from ckanext.ai_translation import jobs

    # A short worker time to live: a worker that dies without saying so (a crash) is forgotten after a minute instead of
    # seven, and until then the page would queue requests nobody is going to run.
    Worker([jobs.QUEUE], **worker_ttl(60)).work(burst=burst)


@ai_translation.command("propose", short_help="Ask the AI for translation proposals for datasets that lack one.")
@click.option("--limit", default=20, show_default=True,
              help="At most this many datasets (at most one AI request per language for each).")
@click.option("--organization", default="", help="Only this organization (name or id).")
@click.option("--include-outdated", is_flag=True, help="Also datasets whose translation is older than the source text.")
@click.option("--dry-run", is_flag=True, help="List the datasets and ask the AI for nothing.")
@click.option("--pause", default=1.0, show_default=True, help="Seconds between datasets.")
@click.option("--public-only", is_flag=True, help="Leave out private datasets: their texts are not sent to the AI service.")
def propose(limit, organization, include_outdated, dry_run, pause, public_only):
    """Store suggested translations as proposals. Nothing is saved to the datasets: an editor reads each proposal at
    /ai-translation/proposals and applies or rejects it. Every request is a paid AI call, so run it deliberately and start
    with a small --limit."""
    from ckan.plugins import toolkit

    from ckanext.ai_translation import ai, proposals
    from ckanext.ai_translation.schema import active_profile

    user = toolkit.get_action("get_site_user")({"ignore_auth": True}, {})["name"]
    context = {"user": user, "ignore_auth": True}
    profile = active_profile()
    if not profile.enabled:
        raise click.ClickException("The metadata schema names no fields or languages to translate.")
    if not dry_run and not ai.ready():
        raise click.ClickException(ai.problem())
    found = stored = failed = 0
    for dataset in proposals.candidates(context, profile, organization, include_outdated,
                                          include_private=not public_only):
        if found >= limit:
            click.echo("Stopped at --limit %d; run again for more." % limit)
            break
        found += 1
        title = dataset.get("title") or dataset["name"]
        if dry_run:
            click.echo("would propose: %s (%s)" % (dataset["name"], title))
            continue
        failed_languages = []
        try:
            item = proposals.propose(context, dataset, profile, include_outdated, failed_languages,
                                     public_only=public_only)
        except (toolkit.ValidationError, ai.AIError) as error:
            failed += 1
            message = (next(iter(error.error_dict.values()), [""])[0] if isinstance(error, toolkit.ValidationError)
                       else str(error))
            click.echo("FAILED %s: %s" % (dataset["name"], message))
            continue
        if item is None:
            click.echo("nothing to suggest: %s" % dataset["name"])
        else:
            stored += 1
            click.echo("proposed: %s" % dataset["name"])
        if failed_languages:
            failed += 1
            click.echo("FAILED %s for: %s (asked again once the proposal is applied, or on the next run without one)"
                       % (dataset["name"], ", ".join(failed_languages)))
        time.sleep(max(0.0, pause))
    if dry_run:
        click.echo("%d dataset(s) would get a proposal." % found)
    else:
        click.echo("%d proposal(s) stored, %d failed. Review them at %s/ai-translation/proposals"
                   % (stored, failed, toolkit.config.get("ckan.site_url", "").rstrip("/")))


@ai_translation.command("doctor", short_help="Check what translation needs and say what is missing.")
def doctor():
    """List the setup checks (the table, the AI connection, the languages, the workers and today's use)."""
    from ckanext.ai_translation import checks

    marks = {checks.OK: "ok     ", checks.WARN: "warning", checks.ERROR: "ERROR  "}
    failed = False
    for check in checks.run_checks():
        click.echo("%s %s: %s" % (marks[check["status"]], check["title"], check["detail"]))
        if check["fix"]:
            click.echo("        -> %s" % check["fix"])
        failed = failed or check["status"] == checks.ERROR
    if failed:
        raise click.exceptions.Exit(1)


def get_commands():
    return [ai_translation]
